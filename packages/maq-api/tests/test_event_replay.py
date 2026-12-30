"""The LAB event replay on synthetic prices: what a signal may know, what an order gets, and what a result is worth."""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.features.orderflow import Trade
from maq_api.intelligence.counterfactual import DataGateClosed
from research_engine import engine, event_replay, runner, tick_replay
from research_engine.event_replay import (
    Account,
    BarClose,
    Config,
    Event,
    Intent,
    Quote,
    replay,
    replay_sessions,
)

from .test_research_engine_engine import simple_spec

T0 = datetime(2024, 3, 5, 14, 0, tzinfo=UTC)
ZERO = timedelta(0)
SECOND, MINUTE = timedelta(seconds=1), timedelta(minutes=1)
XAU = engine.Contract(tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01, contract_size=100.0)
GC = engine.Contract(tick_size=0.1, tick_value=10.0, volume_min=1, volume_step=1, point=0.1, contract_size=100.0)
BUCKETS = ("london_new_york", "london", "new_york", "asia_london", "asia", "off_hours")


def model(spread: float = 0.2) -> engine.SpreadModel:
    return engine.SpreadModel.from_session_buckets(dict.fromkeys(BUCKETS, spread * 100), point=0.01, multiplier=1.0, scenario="base",
                                                   rule="gmt2_gmt3_us_dst", profile_sha256="0" * 64)  # fmt: skip


def config(**kw: Any) -> Config:
    base: dict[str, Any] = {"venue": "XAUUSD", "contract": XAU, "slippage": 0.0, "commission_per_lot": 0.0, "delivery": {"GC": ZERO, "XAUUSD": ZERO},
                            "decide": ZERO, "order": ZERO, "risk": 0.01, "max_open_risk": 0.05,
                            "quotes_of": None if "spread_model" in kw else "venue"}  # fmt: skip
    return Config(**{**base, **kw})


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def xau(seconds: float, bid: float, spread: float = 0.2, late: float = 0.0) -> Quote:
    return Quote("XAUUSD", at(seconds), at(seconds + late), bid, round(bid + spread, 6))


def gc(seconds: float, bid: float, size: tuple[float, float] = (5, 5), late: float = 0.0) -> Quote:
    return Quote("GC", at(seconds), at(seconds + late), bid, round(bid + 0.1, 6), *size, "GCJ4")


def trade(seconds: float, late: float = 0.0) -> Trade:
    return Trade(at(seconds), at(seconds + late), "GCJ4", 1, 2100.0, 3)


def bars(ohlc: Iterable[tuple[float, float, float, float]], begin: datetime = T0) -> list[BarClose]:
    return [BarClose(engine.Bar(begin + k * MINUTE, *x, 0.0), 1) for k, x in enumerate(ohlc)]


def want(name: str = "a", side: Any = "buy", stop: float = 1.0, target: float | None = 2.0, valid: float = 600, hold: float = 3600) -> Intent:
    return Intent(name, side, stop, target, timedelta(seconds=valid), timedelta(seconds=hold))


def once(when: Callable[[Event], bool], *intents: Intent) -> Callable[[Event, datetime], list[Intent]]:
    left = list(intents)

    def signal(e: Event, _: datetime) -> list[Intent]:
        if not left or not when(e):
            return []
        out = left[:]
        left.clear()
        return out

    return signal


def is_trade(e: Event) -> bool:
    return isinstance(e, Trade)


def run(events: list[Any], signal: Any, **kw: Any) -> dict[str, Any]:
    return replay(events, signal, config(**kw), Account(10_000.0))


# ------------------------------------------------------------------ who knows what, and when
def test_the_signal_knows_an_event_only_when_it_has_arrived_and_the_venue_does_not_wait_for_us() -> None:
    seen: list[tuple[datetime, Event]] = []
    inner = once(is_trade, want())

    def signal(e: Event, now: datetime) -> list[Intent]:
        seen.append((now, e))
        return inner(e, now)

    # the trade reaches us at 3 s; the price jumps at 3.1 s, which we hear of at 3.6 s; the order is there at 3.3 s
    events = [xau(0, 2000), trade(1), xau(3.1, 2005, late=0.5), xau(4, 2005)]
    out = run(events, signal, delivery={"GC": 2 * SECOND, "XAUUSD": ZERO}, decide=0.1 * SECOND, order=0.2 * SECOND)
    assert [(n - T0).total_seconds() for n, _ in seen] == [0, 3, 3.6, 4]
    assert out["trades"][0]["entry"] == 2005.2 and out["trades"][0]["opened"] == at(3.3).isoformat()


def test_what_comes_later_changes_nothing_earlier() -> None:
    g = random.Random(5)
    price, events = 2000.0, []
    for k in range(600):
        price += g.gauss(0, 0.15)
        events += [xau(k, round(price, 2), late=g.random()), trade(k + 0.4, late=g.random() * 3)]

    def follow() -> Callable[[Event, datetime], list[Intent]]:
        last: list[float] = []

        def signal(e: Event, now: datetime) -> list[Intent]:
            if isinstance(e, Quote):
                last.append(e.bid)
                return []
            up = len(last) > 5 and last[-1] > last[-5]
            return [want(now.isoformat(), "buy" if up else "sell", 0.8, 0.8, hold=60)]

        return signal

    kw: dict[str, Any] = {"decide": 0.2 * SECOND, "order": 0.1 * SECOND, "slippage": 0.05}
    whole = run(events, follow(), **kw)
    cut = at(300)
    other = [e if e.at < cut else (replace(e, bid=e.bid + 50, ask=e.ask + 50) if isinstance(e, Quote) else e) for e in events]
    changed = run(other, follow(), **kw)
    early = [t for t in whole["trades"] if t["closed"] < cut.isoformat()]
    assert len(early) > 5 and changed["trades"][: len(early)] == early
    assert run(events, follow(), **kw)["digest"] == whole["digest"] != changed["digest"]


def test_the_result_of_a_bar_is_known_at_its_end_not_when_it_opens() -> None:
    """A position is stopped somewhere in the second bar. An order that comes in the middle of it still finds the place taken."""
    prices = bars([(2000, 2000, 2000, 2000), (2000, 2000.1, 1990, 1990), (1990, 1990, 1990, 1990), (1990, 1990, 1990, 1990)])
    asked = iter([want("first"), want("second")])
    out = run([*prices, trade(-30), trade(100)], lambda e, _: [next(asked)] if is_trade(e) else [], spread_model=model())
    assert [t["id"] for t in out["trades"]] == ["first", "second"]
    first, second = out["trades"]
    assert first["opened"] == T0.isoformat() and first["closed"] == at(120).isoformat() and first["reason"] == "stop"
    assert second["opened"] == at(120).isoformat()  # not inside the bar, and with the size after the loss
    assert second["volume"] == pytest.approx(0.99 * first["volume"], abs=0.011)


# ------------------------------------------------------------------ the bar rules and the tick rules are the existing ones
def test_without_delays_bars_give_the_trades_of_the_bar_engine() -> None:
    g = random.Random(11)
    price, series = 2000.0, []
    for k in range(250):
        o = price
        path = [o, *(o := o + g.gauss(0, 0.5) for _ in range(6))]
        price = round(path[-1], 2)
        series.append(engine.Bar(T0 - timedelta(hours=8) + 5 * k * MINUTE, round(path[0], 2), round(max(path), 2), round(min(path), 2), price, 0.0))
    # one session: from 06:00 to 02:50 New York would cross the break, so only what fits
    series = [b for b in series if b.time < datetime(2024, 3, 5, 21, 0, tzinfo=UTC)]
    costs = engine.Costs(slippage=0.05, spread_model=model())
    for side in ("buy", "sell"):
        theirs = engine.run(simple_spec(side=side), series, XAU, costs).trades
        plan = {series[t.signal_index].time: t for t in theirs}

        def signal(e: Event, _: datetime, plan: Any = plan, side: str = side) -> list[Intent]:
            t = plan.get(e.bar.time) if isinstance(e, BarClose) else None
            return [] if t is None else [want(t.entry_time, side, abs(t.entry_price - t.stop), abs(t.target - t.entry_price), hold=900)]

        mine = run([BarClose(b, 5) for b in series], signal, spread_model=model(), slippage=0.05)["trades"]
        assert len(theirs) > 20 and len(mine) == len(theirs)
        for a, b in zip(mine[:-1], theirs[:-1], strict=True):
            assert (a["opened"], a["entry"], a["exit"]) == (b.entry_time, pytest.approx(b.entry_price), pytest.approx(b.exit_price))
            assert a["reason"] == str(b.reason).removesuffix("_gap")


def test_quotes_exit_as_in_the_tick_replay() -> None:
    g = random.Random(3)
    price, quotes, reasons = 2000.0, [], set()
    for k in range(4000):
        price = round(price + g.gauss(0, 0.1), 2)
        quotes.append(xau(k / 2, price, round(0.1 + 0.2 * g.random(), 2)))
    ticks = [tick_replay.Tick(q.at, q.bid, q.ask, k) for k, q in enumerate(quotes)]
    for k in range(100, 3000, 190):
        side: Any = "buy" if k % 380 == 100 else "sell"
        hold = 30 if k > 2000 else 300
        order = tick_replay.StopOrder("a", side, 0.0 if side == "buy" else 1e9, 0.0, None, quotes[k].at, exit_at=quotes[k].at + hold * SECOND,
                                      stop_distance=1.0, target_distance=1.5)  # fmt: skip
        theirs = tick_replay.replay(ticks, [order], tick_replay.ExecConfig(latency=ZERO, slippage_points=5))["trades"][0]
        mine = run(quotes, once(lambda e, k=k: e is quotes[k], want("a", side, 1.0, 1.5, hold=hold)), slippage=0.05)["trades"][0]  # type: ignore[misc]
        assert (mine["opened"], mine["closed"], mine["entry"], mine["exit"]) == (
            theirs["entry_time"], theirs["exit_time"], pytest.approx(theirs["entry"]), pytest.approx(theirs["exit"]))  # fmt: skip
        reasons.add(mine["reason"])
    assert reasons == {"stop", "target", "time"}


def test_a_quote_exactly_at_a_level_reaches_it() -> None:
    for cents in range(200_000, 200_200):
        ask, stop = cents / 100, round(cents / 100 - 0.83, 2)
        t = run([xau(0, round(ask - 0.2, 2)), trade(1), xau(2, stop), xau(3, stop - 5)], once(is_trade, want(stop=0.83)))["trades"][0]
        assert (t["reason"], t["exit"]) == ("stop", stop)


def test_an_order_on_its_way_misses_the_opening_price() -> None:
    prices = bars([(2000, 2001, 1999, 2000.5), (2000.6, 2001, 2000, 2000.9), (2000.8, 2001, 2000, 2000.4)])
    signal = once(lambda e: isinstance(e, BarClose), want())
    out = run(prices, signal, spread_model=model(), order=0.3 * SECOND)
    assert out["trades"][0]["opened"] == at(120).isoformat() and out["trades"][0]["entry"] == pytest.approx(2001.0)
    out = run(prices, once(lambda e: isinstance(e, BarClose), want(valid=30)), spread_model=model(), order=0.3 * SECOND)
    assert out["trades"] == [] and out["refused"] == [{"id": "a", "code": "signal_expired"}]


# ------------------------------------------------------------------ refusals
@pytest.mark.parametrize(("events", "kw", "code"), [
    ([xau(0, 2000), trade(9), xau(10, 2000)], {}, "stale_quote"),
    ([trade(0), xau(1, 2000)], {}, "no_quote"),
    ([xau(0, 2000), xau(1, 0.0), trade(2), xau(3, 2000)], {}, "no_quote"),
    ([xau(0, 2000), xau(1, 2000, -0.1), trade(2), xau(3, 2000)], {}, "no_quote"),
    ([xau(0, 2000), xau(1, float("nan")), trade(2), xau(3, 2000)], {}, "no_quote"),
    ([xau(0, 2000), trade(1), xau(3, 2000)], {"order": 601 * SECOND}, "no_later_price"),
    ([xau(0, 2000, 0.5), trade(1), xau(3, 2000)], {"max_spread": 0.4}, "spread_too_wide"),
    ([xau(0, 2000, 0.95), trade(1), xau(3, 2000)], {"slippage": 0.05}, "stop_inside_spread"),
    ([xau(0, 2000), trade(1), xau(3, 2000)], {"risk": 1e-6}, "no_risk_budget"),
])  # fmt: skip
def test_an_order_without_a_true_price_is_refused(events: list[Any], kw: dict[str, Any], code: str) -> None:
    out = run(events, once(is_trade, want()), **kw)
    assert out["trades"] == [] and out["refused"] == [{"id": "a", "code": code}] and out["end"]["balance"] == 10_000


def test_positions_together_share_one_budget_and_one_side() -> None:
    intents = [want("a"), want("b"), want("c", "sell"), want("d"), want("e"), want("a")]
    out = run([xau(0, 2000), trade(1), xau(2, 2000)], once(is_trade, *intents), max_positions=3, max_open_risk=0.015)
    assert [t["volume"] for t in out["trades"]] == [1.0, 0.49]  # the second gets what is left of 1.5 %, on the lower equity
    assert {r["id"]: r["code"] for r in out["refused"]} == {"c": "opposite_exposure", "d": "no_risk_budget", "e": "no_risk_budget", "a": "duplicate_signal"}
    assert sum(t["planned_loss"] for t in out["trades"]) <= 150


# ------------------------------------------------------------------ liquidity, holes, ambiguity
def test_an_order_takes_no_more_than_the_venue_shows_and_never_twice() -> None:
    events = [gc(0, 2100, (9, 3)), trade(1), gc(2, 2100, (1, 9)), gc(3, 2102.5, (1, 9)), gc(4, 2102.5)]
    out = run(events, once(is_trade, want("a", target=None), want("b", target=None)), venue="GC", contract=GC, risk=0.021, max_positions=2, max_open_risk=0.5)
    assert [(t["id"], t["volume"], t["marks"]) for t in out["trades"]] == [("a", 2, ["end_of_data"]), ("b", 1, ["end_of_data", "partial_fill"])]
    out = run(events, once(is_trade, want("a"), want("b")), venue="GC", contract=GC, risk=0.03, max_positions=2, max_open_risk=0.5)
    assert out["refused"] == [{"id": "b", "code": "no_displayed_size"}]
    t = out["trades"][0]
    assert t["reason"] == "target" and t["marks"] == ["exit_beyond_displayed"] and t["evidence"] == "inconclusive"  # 3 to sell, 1 is bid for
    assert "liquidity_unknown" not in out["counts"]
    assert run([xau(0, 2000), trade(1), xau(2, 2000)], once(is_trade, want()))["counts"]["liquidity_unknown"] == 1


def test_after_a_hole_a_target_proves_nothing_and_a_stop_costs_what_was_seen() -> None:
    won = run([xau(0, 2000), trade(0.5), xau(60, 2004)], once(is_trade, want()))["trades"][0]
    assert (won["reason"], won["evidence"], won["worst_r"]) == ("gap_unresolved", "inconclusive", -1.0)
    assert won["exit"] == won["target"] and won["r"] == pytest.approx(2.0)  # never better than the target
    lost = run([xau(0, 2000), trade(0.5), xau(60, 1995)], once(is_trade, want()))["trades"][0]
    assert (lost["reason"], lost["exit"], lost["evidence"]) == ("stop", 1995, "inconclusive") and lost["r"] == pytest.approx(-5.2)
    broken = run([xau(0, 2000), trade(0.5), xau(1, 0.0), xau(2, 2000)], once(is_trade, want()))
    assert broken["counts"]["broken_quotes"] == 1 and broken["trades"][0]["reason"] == "end_of_data"  # a price of 0 is no stop


def test_a_bar_that_touches_both_is_a_stop_and_says_so() -> None:
    both = bars([(2000, 2000, 2000, 2000), (2000, 2005, 1995, 2000), (2000, 2000, 2000, 2000)])
    for side in ("buy", "sell"):
        t = run(both, once(lambda e: isinstance(e, BarClose), want("a", side)), spread_model=model())["trades"][0]
        assert (t["reason"], t["marks"], t["evidence"]) == ("stop", ["ambiguous"], "inconclusive") and t["r"] == pytest.approx(-1.0)
    lost = bars([(2000, 2000, 2000, 2000), (2000, 2000.5, 2000, 2000), (2000, 2000, 2000, 2000), (2005, 2005, 2005, 2005)])
    del lost[2]
    t = run(lost, once(lambda e: isinstance(e, BarClose), want()), spread_model=model())["trades"][0]
    assert (t["reason"], t["marks"], t["worst_r"]) == ("gap_unresolved", ["unseen_gap"], -1.0)


def test_a_target_in_the_bar_of_the_time_limit_is_unproven() -> None:
    prices = bars([(2000, 2000, 2000, 2000), (2000, 2005, 2000, 2004), (2004, 2004, 2004, 2004)])
    for hold, marks in ((30, ["ambiguous"]), (60, [])):
        t = run(prices, once(lambda e: isinstance(e, BarClose), want(hold=hold)), spread_model=model())["trades"][0]
        assert (t["reason"], t["marks"]) == ("target", marks)


def test_the_time_limit_waits_for_a_fresh_quote() -> None:
    fresh = run([xau(0, 2000), trade(1), xau(5, 2000.5), xau(9, 2001)], once(is_trade, want(hold=5)), order=SECOND)["trades"][0]
    assert (fresh["reason"], fresh["closed"], fresh["exit"]) == ("time", at(8).isoformat(), 2000.5)  # there at 2, held 5, there at 8
    late = run([xau(0, 2000), trade(1), xau(9, 2001)], once(is_trade, want(hold=5)))["trades"][0]
    assert (late["reason"], late["closed"], late["marks"]) == ("time", at(9).isoformat(), ["late_exit"])


# ------------------------------------------------------------------ money
@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("last", [1990, 1999.5, 2010])
def test_the_costs_explain_the_whole_difference_and_keep_their_names(side: str, last: float) -> None:
    kw: dict[str, Any] = {"slippage": 0.1, "commission_per_lot": 7.0}
    signal = once(is_trade, want("a", side))
    t = run([xau(0, 2000, 0.3), trade(1), xau(2, last, 0.5), xau(3, last, 0.5)], signal, **kw)["trades"][0]
    assert t["net"] == pytest.approx(t["before_costs"] - sum(t["costs"].values()), abs=1e-5)
    assert t["costs"]["spread"] == pytest.approx((0.3 if side == "buy" else 0.5) * 100 * t["volume"])
    assert t["costs"]["slippage"] == pytest.approx((0.1 if t["reason"] == "target" else 0.2) * 100 * t["volume"])
    assert t["planned_loss"] == pytest.approx((1.1 * 100 + 7) * t["volume"]) and t["r"] == pytest.approx(t["net"] / t["planned_loss"], abs=1e-5)


def test_measured_and_modelled_costs_of_two_venues_never_meet() -> None:
    kw: dict[str, Any] = {"slippage": 0.1, "commission_per_lot": 5.0}
    one = run([gc(0, 2100), trade(1), gc(2, 2090)], once(is_trade, want()), venue="GC", contract=GC, risk=0.05, **kw)
    two = run(bars([(2000, 2000, 2000, 2000), (2000, 2000, 1990, 1990)]), once(lambda e: isinstance(e, BarClose), want()), spread_model=model(), **kw)
    costs = event_replay.summary([*one["trades"], *two["trades"]])["costs"]
    assert {(v, b): sorted(c) for v, by in costs.items() for b, c in by.items()} == {
        ("GC", "measured"): ["spread"], ("GC", "modelled"): ["commission", "slippage"], ("XAUUSD", "modelled"): ["commission", "slippage", "spread"]}  # fmt: skip


def test_quotes_of_a_third_party_are_priced_with_our_own_spread_and_never_called_measured() -> None:
    """HistData asks 0.35 around the middle; our own model says 0.2. The order pays 0.2, and the record says that it was modelled."""
    own, foreign = [xau(0, 100.0, 0.2), xau(1, 101.0, 0.2)], [xau(0, 99.925, 0.35), xau(1, 100.925, 0.35)]  # the same middles
    go = lambda: once(lambda e: e.at == at(0), want(hold=1))  # noqa: E731
    a = replay(own, go(), config(), Account(10_000.0))
    b = replay(foreign, go(), config(spread_model=model(0.2), quotes_of="third_party"), Account(10_000.0))
    assert [t["entry"] for t in b["trades"]] == [t["entry"] for t in a["trades"]] == [pytest.approx(100.2)]
    assert b["trades"][0]["net"] == pytest.approx(a["trades"][0]["net"]) and b["trades"][0]["costs"]["spread"] == pytest.approx(a["trades"][0]["costs"]["spread"])
    assert (a["trades"][0]["basis"]["spread"], b["trades"][0]["basis"]["spread"]) == ("measured", "modelled")


@pytest.mark.parametrize("spread", [-1.0, 200.0], ids=["crossed", "bid below zero"])
def test_a_broken_quote_of_a_third_party_is_no_price(spread: float) -> None:
    bad = xau(0, 101.0 if spread < 0 else -1.0, spread)
    out = replay([bad, xau(1, 100.0)], once(lambda e: e.at == at(0), want(hold=1)), config(spread_model=model(), quotes_of="third_party"), Account(10_000.0))
    assert out["trades"] == [] and out["counts"]["broken_quotes"] == 1


def test_a_run_by_quotes_says_whose_they_are() -> None:
    for kw, words in (({"quotes_of": None}, "whose quotes"), ({"quotes_of": "third_party"}, "our own spread model"),
                      ({"quotes_of": "venue", "spread_model": model()}, "our own spread model")):  # fmt: skip
        with pytest.raises(ValueError, match=words):
            replay([xau(0, 100.0)], once(lambda _: True), config(**kw), Account(10_000.0))
    with pytest.raises(ValueError, match="bars price this run"):
        replay(bars([(100, 101, 99, 100)]), once(lambda _: True), config(spread_model=model(), quotes_of="venue"), Account(10_000.0))
    with pytest.raises(ValueError, match="XAUUSD only"):
        replay([gc(0, 100.0)], once(lambda _: True), config(venue="GC", contract=GC, spread_model=model(), quotes_of="third_party"), Account(10_000.0))


def test_the_drawdown_is_that_of_the_worst_price_inside_a_bar() -> None:
    dip = bars([(2000, 2000, 2000, 2000), (2000, 2003, 1999.3, 2003), (2003, 2003, 2003, 2003)])
    out = run(dip, once(lambda e: isinstance(e, BarClose), want()), spread_model=model())
    assert out["trades"][0]["reason"] == "target" and out["end"]["drawdown"] == pytest.approx(0.009, abs=1e-6)  # 0.9 of the 1.0 risked


# ------------------------------------------------------------------ what one run may be
def test_what_a_run_cannot_mean_is_refused() -> None:
    nothing = once(is_trade)
    flat = [(2000.0, 2000.0, 2000.0, 2000.0)] * 2
    with pytest.raises(ValueError, match="never by both"):
        run([*bars(flat), xau(0, 2000)], nothing, spread_model=model())
    with pytest.raises(ValueError, match="with a spread model"):
        run(bars(flat), nothing)
    with pytest.raises(ValueError, match="no price of XAUUSD"):
        run([gc(0, 2100)], nothing)
    with pytest.raises(ValueError, match="two contracts"):
        run([gc(0, 2100), replace(gc(1, 2110), contract="GCM4")], nothing, venue="GC", contract=GC)
    with pytest.raises(ValueError, match="one session"):
        run([xau(0, 2000), xau(9 * 3600, 2000)], nothing)
    with pytest.raises(ValueError, match="order of time"):
        run(bars(flat)[::-1], nothing, spread_model=model())
    with pytest.raises(ValueError, match="max_quote_age"):
        config(max_quote_age=timedelta(seconds=60), max_gap=timedelta(seconds=10))
    with pytest.raises(ValueError, match="a stop"):
        run([xau(0, 2000), trade(1)], once(is_trade, want(stop=0.0)))


def test_real_data_need_the_same_permission_as_everywhere() -> None:
    nothing, cfg = once(is_trade), config()
    with pytest.raises(DataGateClosed, match="authorization reference"):
        replay([xau(0, 2000)], nothing, cfg, Account(10_000.0), source="authorized_dev")
    held = datetime(2026, 9, 1, 14, tzinfo=UTC)
    with pytest.raises(DataGateClosed, match="protected window"):
        replay([Quote("XAUUSD", held, held, 2000, 2000.2)], nothing, cfg, Account(10_000.0), source="authorized_dev", authorization_ref="x")
    late = Trade(held, held, "GCZ6", 1, 2100.0, 1)
    with pytest.raises(DataGateClosed, match="authorized periods"):  # with GC the operator's periods hold for synthetic dates too
        replay([Quote("XAUUSD", held, held, 2000, 2000.2), late], nothing, cfg, Account(10_000.0))


def test_sessions_run_on_one_account_in_their_order() -> None:
    def day(k: int) -> list[Any]:
        move = timedelta(days=k)
        return [replace(q, at=q.at + move, received=q.received + move) for q in (xau(0, 2000), xau(1, 1990))]

    def signal(e: Event, now: datetime) -> list[Intent]:
        return [want(now.isoformat())] if isinstance(e, Quote) and e.bid == 2000 else []

    out = replay_sessions([day(0), day(1)], signal, config(), 10_000.0)
    first, second = out["trades"]
    assert second["volume"] < first["volume"] and out["end"]["balance"] == pytest.approx(10_000 + first["net"] + second["net"])
    assert out["end"]["drawdown"] == pytest.approx(1 - out["end"]["balance"] / 10_000) and out["summary"]["reliable"]["trades"] == 2
    with pytest.raises(ValueError, match="order of time"):
        replay_sessions([day(1), day(0)], signal, config(), 10_000.0)


def test_it_is_no_part_of_the_recorded_engines() -> None:
    assert "event_replay.py" not in runner.ENGINE_FILES
