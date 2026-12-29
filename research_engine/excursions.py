"""How far a trade went for and against us before it ended (``techi-dev-excursions/1``): a diagnosis of development runs, never a gate.

Computed AFTER ``engine.run`` from its trades and the same bars; the engine does not know this module, so no entry, stop, target, exit
or result can change. Each figure is a pair ``[certain, possible]``, because a bar gives its high and its low and never their order:

* a bar held from open to close: both extremes were seen;
* the bar of the exit: a stop or a target inside it ended the trade at a moment nobody knows. Its open was certainly seen, its other
  extreme only possibly. The adverse move of a stop is the stop itself, the favourable move of a target the target itself. The engine
  takes the stop first when a bar holds both, so before a stop the target was not reached;
* an exit at a bar's open (time, session, signal, gap) saw nothing of that bar but its open.

Prices are those a position is closed at: the bid for a BUY, the ask for a SELL. Bars are bids; the ask is the bid plus the MODELLED
spread of the bar, never an observed one. The reference is the fill, so a position starts against us by the spread and the slippage.
Times are known to one bar (``source_minutes`` inside a partial bar) and are intervals. Nothing here is accurate to a tick; for ordered
ticks use ``of_replay``. Prices of minutes that are missing from the data were never seen: such a trade names them (``unseen_minutes``), and
its pair bounds only what the bars hold.

What it may not be used for: choosing the stop or the target of an existing version on the data it was measured on. A large MFE is no edge:
a random entry has one too.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from research_engine import engine, factors, tick_replay

FORMAT: Final = "techi-dev-excursions/1"
RESOLUTION: Final = "bar extremes: [certain, possible]; the order inside a bar is unknown; the ask is the bid plus the modelled spread; minutes missing from the data were not seen"
#: the end of the data closes at a bar's close; a stop or a target inside a bar; every other exit is at an open
_END: Final = "boundary"


def _units(bar: engine.Bar) -> Sequence[engine.Bar]:
    return bar.source if bar.partial and bar.source else (bar,)


def measure(trade: engine.Trade, bars: Sequence[engine.Bar], costs: engine.Costs, contract: engine.Contract, step: timedelta,
            atr: float | None, source: timedelta | None = None, closures: Sequence[tuple[datetime, datetime]] = ()) -> dict[str, Any]:  # fmt: skip
    """One closed trade. Distances in units of the planned risk (fill to first stop); ``atr`` turns them into ATR14."""
    assert trade.exit_index is not None and trade.exit_price is not None and trade.exit_time is not None
    sign, entry = (1 if trade.side == "buy" else -1), trade.entry_price
    risk = abs(entry - trade.stop)
    start, ended, reason = datetime.fromisoformat(trade.entry_time), datetime.fromisoformat(trade.exit_time), str(trade.reason)
    seen: list[tuple[datetime, datetime, float, float]] = []  # from, to, best, worst: certainly seen
    maybe: tuple[float, float] | None = None  # best and worst of the exit bar that may lie after the exit
    inside, last, before, unseen = False, bars[trade.entry_index], step, 0.0

    def move(price: float) -> float:
        return sign * (price - entry)

    for i in range(trade.entry_index, trade.exit_index + 1):
        width = step if not bars[i].partial else source or step
        for unit in _units(bars[i]):
            if i == trade.exit_index and unit.time > ended and reason != _END:
                break
            if unit.time > last.time + before:
                unseen += engine.missing_open_minutes(last.time, unit.time, before, closures)
            last, before = unit, width
            shift = engine.bar_spread(unit, costs) if sign < 0 else 0.0
            opened, high, low = move(unit.open + shift), move(unit.high + shift), move(unit.low + shift)
            best, worst, until = max(high, low), min(high, low), unit.time + width
            if i == trade.exit_index and unit.time == ended and reason != _END:
                level = move(trade.exit_price) + (0.0 if reason == "target" else costs.slippage)  # the market's price, not the fill
                inside = opened < level if reason == "target" else reason == "stop" or reason.endswith("_stop")
                if not inside:  # at the open: beyond a target the fill is the target, behind missing minutes the worse of the two
                    seen.append((unit.time, unit.time, level, level))
                elif reason == "target":
                    seen.append((unit.time, until, level, min(opened, level)))
                    maybe = (level, worst)
                else:
                    seen.append((unit.time, until, max(opened, level), level))
                    cap = best if trade.target is None else min(best, move(trade.target))
                    maybe = (cap, level)
                break
            seen.append((unit.time, until, best, worst))

    def minutes(at: datetime) -> float:
        return round((at - start).total_seconds() / 60, 3)

    def extreme(values: Sequence[float], other: float | None) -> tuple[list[float], list[float]]:
        """The pair, and the interval in which it was reached (the first bar that holds it)."""
        top = max(values)
        k = next(i for i, v in enumerate(values) if v >= top - 1e-9)  # a close and the next open are one price
        certain, possible = max(0.0, top), max(0.0, top, other if other is not None else top)
        first = (seen[k][0], seen[k][1]) if top > 0 else (start, start)  # it never went that way: the fill itself
        return [certain, possible], [minutes(first[0]), minutes(seen[-1][1] if possible > certain else first[1])]

    good, good_at = extreme([x[2] for x in seen], None if maybe is None else maybe[0])
    bad, bad_at = extreme([-x[3] for x in seen], None if maybe is None else -maybe[1])
    order = "never_favourable" if good[1] <= 0 else "mfe_first" if good_at[1] <= bad_at[0] else "mae_first" if bad_at[1] <= good_at[0] else "unknown"
    vpp = contract.value_per_price * trade.volume
    paid = engine.bar_spread(bars[trade.entry_index] if sign > 0 else last, costs) * vpp
    slipped = (1 if reason == "target" else 2) * costs.slippage * vpp
    unit_r = risk * vpp
    until_end = minutes(seen[-1][1])
    held = [until_end, until_end] if reason == _END else [minutes(ended), until_end if inside else minutes(ended)]

    def r(x: float) -> float | None:
        return round(x / risk, 6) if risk > 0 else None

    return {
        "side": trade.side, "exit_reason": reason, "mfe_r": [r(x) for x in good], "mae_r": [r(x) for x in bad],
        "mfe_atr": None if not atr else [round(x / atr, 6) for x in good], "mae_atr": None if not atr else [round(x / atr, 6) for x in bad],
        "mfe_minutes": good_at, "mae_minutes": bad_at, "order": order,
        "held_minutes": held, "unseen_minutes": round(unseen, 3),
        "spread": round(paid, 6), "slippage": round(slipped, 6), "commission": round(trade.commission, 6), "swap": round(trade.swap, 6),
        "gross": round(trade.gross, 6), "net": round(trade.net, 6), "net_r": None if unit_r <= 0 else round(trade.net / unit_r, 6),
        "costs_r": None if unit_r <= 0 else round((paid + slipped + trade.commission - trade.swap) / unit_r, 6),
    }  # fmt: skip


def rows(trades: Iterable[engine.Trade], bars: Sequence[engine.Bar], costs: engine.Costs, contract: engine.Contract, step: timedelta,
         source: timedelta | None = None, closures: Sequence[tuple[datetime, datetime]] = ()) -> list[dict[str, Any]]:  # fmt: skip
    """``trade_id`` as in the run's trade list. ATR14 at the signal bar, from complete bars as the engine's own: known before the entry."""
    whole = [i for i, b in enumerate(bars) if not b.partial]
    atr = dict(zip(whole, factors.atr_sma([bars[i] for i in whole], factors.ATR_N), strict=True))
    return [{"trade_id": k + 1, **measure(t, bars, costs, contract, step, atr.get(t.signal_index), source, closures)}
            for k, t in enumerate(trades) if t.exit_index is not None]  # fmt: skip


def _share(found: Sequence[Mapping[str, Any]], test: Callable[[Mapping[str, Any], int], bool]) -> list[float] | None:
    return [round(sum(test(x, k) for x in found) / len(found), 6) for k in (0, 1)] if found else None


def summary(found: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The figures kept with the evidence. Shares are ``[certain, possible]`` too."""
    known = [x for x in found if x["net_r"] is not None]

    def middle(part: Sequence[Mapping[str, Any]], key: str) -> list[float] | None:
        return [round(statistics.median(x[key][k] for x in part), 6) for k in (0, 1)] if part else None

    def group(part: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        return {"n": len(part), **{key: middle(part, key) for key in ("mfe_r", "mae_r", "mfe_minutes", "mae_minutes", "held_minutes")}}

    won, lost = [x for x in known if x["net"] > 0], [x for x in known if x["net"] <= 0]
    return {
        "format": FORMAT, "gating": False, "resolution": RESOLUTION, "trades": len(found), "without_risk": len(found) - len(known),
        "winners": group(won), "losers": group(lost),
        "losers_that_reached_1r": _share(lost, lambda x, k: x["mfe_r"][k] >= 1.0),
        "losers_never_above_the_fill": _share(lost, lambda x, k: x["mfe_r"][1 - k] <= 0.0),
        "winners_that_went_half_r_against": _share(won, lambda x, k: x["mae_r"][k] >= 0.5),
        "order": {k: sum(x["order"] == k for x in known) for k in ("mfe_first", "mae_first", "never_favourable", "unknown")},
        "with_unseen_minutes": sum(x["unseen_minutes"] > 0 for x in found),
        "costs_r": None if not known else round(statistics.median(x["costs_r"] for x in known), 6),
    }  # fmt: skip


def of_replay(replay: Mapping[str, Any], ticks: Sequence[tick_replay.Tick], cfg: tick_replay.ExecConfig) -> list[dict[str, Any]]:
    """The same question where the order is known: every trade of a ``tick_replay.replay`` over the same ticks. One figure instead of a pair,
    the times in milliseconds. The ticks of a trade are those after its fill up to its exit, by their number: two ticks may share a time. A
    target fills at its own price: what the last tick gave beyond it was never ours."""
    at = {(e["kind"], e["order"]): e["seq"] for e in replay["events"] if e["kind"] in ("fill", "exit")}
    out = []
    for t in replay["trades"]:
        sign, first, last = (1 if t["side"] == "buy" else -1), at["fill", t["order"]], at["exit", t["order"]]
        entered = datetime.fromisoformat(t["entry_time"])
        best, worst = (0.0, entered), (0.0, entered)
        for tick in ticks:
            if not first < tick.seq <= last:
                continue
            bid, ask, _ = tick_replay._stress(tick, cfg)
            x = sign * ((bid if sign > 0 else ask) - t["entry"])
            if tick.seq == last and t["reason"] == "take_profit":
                x = min(x, sign * (t["exit"] - t["entry"]))
            best, worst = max(best, (x, tick.time), key=lambda p: p[0]), min(worst, (x, tick.time), key=lambda p: p[0])
        risk = abs(t["entry"] - t["stop_loss"])

        def ms(moment: datetime, start: datetime = entered) -> int:
            return round((moment - start).total_seconds() * 1000)

        out.append({"order": t["order"], "side": t["side"], "exit_reason": t["reason"], "mfe_r": round(best[0] / risk, 6) if risk else None,
                    "mae_r": round(-worst[0] / risk, 6) if risk else None, "mfe_ms": ms(best[1]), "mae_ms": ms(worst[1]),
                    "held_ms": ms(datetime.fromisoformat(t["exit_time"])), "net_r": t["r"]})  # fmt: skip
    return out
