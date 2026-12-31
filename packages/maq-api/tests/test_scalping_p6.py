"""Protocol 6 (OD-52, operator 2026-12-24): a quicker M5 trend, the 30-minute context, and the price of every entry checked.

Synthetic prices only: these tests prove the rules, never an edge."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import ScalpEvent
from maq_api.scalping import ledger, protocol, schedule, signals, view
from maq_api.scalping.risk import Refused, plan_problem

from .scalping_support import CONFIG, NOW, VALUE, activate, bind_terminal, market
from .test_scalping_ticks import TickRig, last

V5, V6 = protocol.PROTOCOL_V5_SHA256, protocol.PROTOCOL_V6_SHA256
Path = Callable[[int], float]


def walk(seed: int, minutes: int, drift: Path = lambda _: 0.0, sd: float = 0.5) -> list[Any]:
    """Completed M1 bars around 5000 with a drift per minute."""
    g, price, out = random.Random(seed), 5000.0, []
    for i in range(minutes):
        prices = [price]
        for _ in range(12):
            price += drift(i) / 12 + g.gauss(0, sd / 12**0.5)
            prices.append(price)
        out.append(SimpleNamespace(time=NOW + timedelta(minutes=i), open=prices[0], high=max(prices), low=min(prices), close=price))
    return out


def fives(m1: list[Any]) -> list[Any]:
    groups = [m1[i : i + 5] for i in range(0, len(m1) - 4, 5)]
    return [SimpleNamespace(time=g[0].time, open=g[0].open, high=max(b.high for b in g), low=min(b.low for b in g), close=g[-1].close) for g in groups]


def found(m1: list[Any], first: int = 600, v2: bool = True) -> list[tuple[int, Any, list[Any], list[Any]]]:
    """Every signal of the series with the bars it was judged on."""
    m5, out = fives(m1), []
    for k in range(first, len(m1)):
        a, b = m1[k - 119 : k + 1], m5[max(0, (k + 1) // 5 - 119) : (k + 1) // 5]
        out += [(k, c, a, b) for c in signals.evaluate(a, b, 0.05, VALUE, CONFIG, v2=v2)]
    return out


def mirrored(bars: list[Any]) -> list[Any]:
    return [SimpleNamespace(time=b.time, open=1e4 - b.open, high=1e4 - b.low, low=1e4 - b.high, close=1e4 - b.close) for b in bars]


NOISE = [found(walk(seed, 1500)) for seed in (1, 2)]


# ---------------------------------------------------------------- the three strategies, each on its own
@pytest.mark.parametrize("name", ["breakout", "pullback", "reversion"])
def test_every_signal_keeps_its_own_rule(name: str) -> None:
    seen = [x for run in NOISE for x in run if x[1].strategy == name]
    assert {c.side for _, c, _, _ in seen} == {"BUY", "SELL"}
    for _, c, m1, m5 in seen:
        sign, (last_bar, before) = (1 if c.side == "BUY" else -1), (m1[-1], m1[-2])
        direction = signals.trend(m5, 9, 21)[0]  # type: ignore[index]
        level = c.facts["level"]
        assert c.facts["close"] == last_bar.close and sign * (last_bar.close - level) > 0  # true when it is born
        if name == "reversion":
            assert direction == 0 and level == (min(last_bar.low, before.low) if sign > 0 else max(last_bar.high, before.high))
            continue
        assert direction == sign and sign * (m5[-1].close - m5[-7].close) > 0
        window = m1[-21:-1]
        if name == "breakout":
            assert level == (max(b.high for b in window) if sign > 0 else min(b.low for b in window))
        else:
            assert before.low <= signals.ema([b.close for b in m1[:-1]], 20) <= before.high
            assert level == signals.ema([b.close for b in m1], 20)


def test_buy_and_sell_are_mirror_images() -> None:
    m1 = walk(3, 1300)
    other = {"BUY": "SELL", "SELL": "BUY"}
    one, two = found(m1), found(mirrored(m1))
    assert len(one) > 50 and [(k, c.strategy, other[c.side]) for k, c, _, _ in one] == [(k, c.strategy, c.side) for k, c, _, _ in two]


def test_the_context_refuses_a_signal_against_the_last_thirty_minutes() -> None:
    k, _, m1, m5 = next(x for run in NOISE for x in run if x[1].strategy == "breakout" and x[1].side == "BUY")
    assert k
    for shift in (0.0, 5.0):  # no move at all, and a fall
        earlier = SimpleNamespace(**{**vars(m5[-7]), "close": m5[-1].close + shift, "high": max(m5[-7].high, m5[-1].close + shift)})
        bent = [*m5[:-7], earlier, *m5[-6:]]
        if signals.trend(bent, 9, 21)[0] == 1:  # type: ignore[index]
            assert not [c for c in signals.evaluate(m1, bent, 0.05, VALUE, CONFIG, v2=True) if c.strategy != "reversion"]


def test_a_signal_of_version_6_has_its_own_identity() -> None:
    at = NOW
    assert signals.signal_id("breakout", "BUY", at) != signals.signal_id("breakout", "BUY", at, signals.SIGNALS_V2)
    old = [c for _, c, _, _ in found(walk(1, 900), v2=False)]
    assert old and all(set(c.facts) == {"m5_ema_distance", "m5_atr", "m15_change", "h1_change"} for c in old)


# ---------------------------------------------------------------- markets
def sides(m1: list[Any], first: int, last_minute: int, v2: bool) -> list[str]:
    return [c.side for k, c, _, _ in found(m1[:last_minute], first, v2) if c.strategy != "reversion"]


def test_a_steady_trend_is_followed() -> None:
    for drift, side in ((0.3, "BUY"), (-0.3, "SELL")):
        m1 = walk(5, 1000, lambda _, d=drift: d)  # type: ignore[misc]
        new, old = sides(m1, 600, 1000, True), sides(m1, 600, 1000, False)
        assert set(new) == {side} and len(new) >= 0.8 * len(old)


def test_after_a_turn_the_old_side_ends_sooner_and_the_new_one_begins() -> None:
    old_side: dict[bool, int] = {True: 0, False: 0}
    new_side: dict[bool, int] = {True: 0, False: 0}
    for seed in range(6):
        m1 = walk(20 + seed, 860, lambda i: 0.3 if i < 700 else -0.3)
        for v2 in (True, False):
            after = sides(m1, 700, 860, v2)
            old_side[v2] += after.count("BUY")
            new_side[v2] += after.count("SELL")
    assert old_side[True] < old_side[False] and new_side[True] > new_side[False]


# ---------------------------------------------------------------- the price of the entry
def ask(side: str, bid: float, spread: float = 0.1, stop: float = 2.0, target: float = 2.8, level: float = 999.5) -> str | None:
    if side == "SELL":  # the same case in the mirror
        bid, level = 2000 - bid, 2000 - level
    problem = plan_problem(CONFIG, side, {"level": level, "close": 1000.0}, stop, target, VALUE, market(bid, NOW, spread))
    return problem.code if problem is not None else None


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_the_entry_check(side: str) -> None:
    assert ask(side, 1000.0) is None and ask(side, 999.6) is None
    assert ask(side, 999.5) == "level_lost" and ask(side, 998.0) == "level_lost"  # a false breakout is back at its level
    # stop 2.0, target 2.8, exit costs 0.17: 1:1 is reached after a run of (2.8 - 2.0 - 0.34) / 2 = 0.23
    assert ask(side, 1000.22) is None and ask(side, 1000.24) == "entry_chased"
    assert ask(side, 1000.0, spread=0.39) is None and ask(side, 1000.0, spread=0.41) == "stop_too_tight"


def test_a_price_beyond_the_plans_own_stop_is_no_entry_even_before_its_level() -> None:
    assert ask("BUY", 998.01, level=996.0) is None and ask("BUY", 998.0, level=996.0) == "level_lost"
    assert ask("SELL", 998.01, level=996.0) is None and ask("SELL", 998.0, level=996.0) == "level_lost"


def test_the_floor_is_one_whatever_minimum_the_operator_chose() -> None:
    """A minimum of 3 already moved the target; measured against itself any run at all would refuse the entry."""
    strict = CONFIG.model_copy(update={"min_reward_risk": 3.0})
    for bid, code in ((1001.0, None), (1003.0, "entry_chased")):
        problem = plan_problem(strict, "BUY", {"level": 999.0, "close": 1000.0}, 2.0, 6.7, VALUE, market(bid, NOW, 0.1))
        assert (problem.code if problem else None) == code


def test_a_plan_without_its_level_opens_nothing() -> None:
    for facts in ({}, {"level": 999.0}, {"close": 1000.0}):
        assert isinstance(plan_problem(CONFIG, "BUY", facts, 2.0, 2.8, VALUE, market(1000, NOW)), Refused)


# ---------------------------------------------------------------- a shortened session with published hours
def test_the_24th_of_december_2026_is_traded_until_its_own_time_only() -> None:
    def why(day: int, hour: int, minute: int, holding: float = 900, month: int = 12, year: int = 2026) -> str | None:
        return schedule.no_entry(datetime(year, month, day, hour, minute, tzinfo=UTC), holding, shortened=True)

    assert why(24, 12, 0) is None and why(24, 17, 59) is None
    assert why(24, 18, 0) == why(24, 18, 50) == "close_guard"
    assert why(24, 15, 29, holding=3 * 3600) is None and why(24, 15, 31, holding=3 * 3600) == "close_guard"  # flat before the broker's 18:45
    assert why(23, 23, 30) == "reopen_guard"  # the session's own first hour
    for day, month, year in ((25, 12, 2026), (31, 12, 2026), (24, 12, 2027)):  # nothing else opens
        assert why(day, 12, 0, month=month, year=year) in ("holiday_session", "market_closed")
    assert schedule.no_entry(datetime(2026, 12, 24, 12, tzinfo=UTC), 900) == "holiday_session"  # versions 4 and 5


# ---------------------------------------------------------------- in the engine
def rig_of(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, version: str) -> TickRig:
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)
    rig = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, version)
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        activate(db, CONFIG, rig.now, protocol_sha256=version)
    rig.send(1000, run=False)
    rig.engine.tick(rig.now)
    return rig


PLAN = {"stop": 2.0, "target": 2.8}


@pytest.mark.parametrize("version", [V5, V6], ids=["protocol-5", "protocol-6"])
@pytest.mark.parametrize(("side", "level", "bid", "code"), [
    ("BUY", 999.7, 999.6, "level_lost"), ("SELL", 1000.3, 1000.4, "level_lost"),
    ("BUY", 999.7, 1000.4, "entry_chased"), ("SELL", 1000.3, 999.6, "entry_chased")])  # fmt: skip
def test_the_fill_is_refused_when_the_signal_is_no_longer_true(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch,
                                                               side: str, level: float, bid: float, code: str, version: str) -> None:  # fmt: skip
    rig = rig_of(make_client, monkeypatch, version)
    rig.send(1000, 40, run=False)
    rig.offer("x", 1000.0, side, level=level, **PLAN)
    assert rig.statuses() == ["reserved"]
    rig.send(bid, 0.3)
    if version == V5:  # enters at the same tick, as before
        assert last(rig).status == "open"
        return
    assert (last(rig).status, last(rig).close_reason) == ("cancelled", code)
    rig.send(1000, 0.3)
    assert rig.statuses() == ["cancelled"]  # not tried again


def test_the_seconds_before_the_decision_count_too(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    rig = rig_of(make_client, monkeypatch, V6)
    for name, bid, code in (("lost", 999.6, "level_lost"), ("ran", 1000.4, "entry_chased")):
        rig.send(bid, 70, run=False)
        rig.offer(name, 1000.0, level=999.7, **PLAN)
        assert rig.statuses() == []
        event = [e for e in rig.rows(ScalpEvent) if e.kind == "decision"][-1]
        assert (event.event, event.code) == ("refused", code) and event.details["side"] == "BUY"


def test_a_small_run_still_fills_with_the_real_costs(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    rig = rig_of(make_client, monkeypatch, V6)
    rig.send(1000, 40, run=False)
    rig.offer("x", 1000.0, **PLAN)
    rig.send(1000.2, 0.3)  # 0.23 is the limit: a cost taken for the whole volume instead of one lot would refuse this
    assert last(rig).status == "open" and last(rig).volume != 1


def test_the_rules_follow_the_protocol_back_and_forth(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    rig = rig_of(make_client, monkeypatch, V6)
    engine: Any = rig.engine
    for version in (V6, V5, V6, V5):
        with rig.ctx.database.session() as db:
            activate(db, CONFIG, rig.now, protocol_sha256=version)
            stale_flag, engine.v6 = engine.v6, version != V6  # as an engine that followed the other version
            assert engine.reader(db, ledger.account(db)).v6 is (version == V6)
            engine.v6 = stale_flag
        rig.send(1000, 1.1)
        assert engine.v6 is (version == V6)


@pytest.mark.parametrize("version", [V5, V6], ids=["protocol-5", "protocol-6"])
def test_a_running_version_keeps_its_rules_and_a_good_entry_its_plan(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch,
                                                                     version: str) -> None:  # fmt: skip
    """Version 6 is offered; a running version 5 still asks for its own signals. The plan of an accepted entry is the same in both."""
    rig, asked = rig_of(make_client, monkeypatch, version), []

    def evaluate(*_: Any, **kw: Any) -> list[Any]:
        asked.append(kw)
        return rig.found

    monkeypatch.setattr(signals, "evaluate", evaluate)
    rig.open(**PLAN)
    assert asked[-1] == ({"v2": True} if version == V6 else {}) and rig.engine.v6 is (version == V6)  # type: ignore[attr-defined]
    p = last(rig)
    assert (p.entry_price, p.stop_loss, p.take_profit) == pytest.approx((1000.3, 998.3, 1003.1))
    assert p.risk_money == pytest.approx(p.volume * (2.1 * VALUE + 7))
    with rig.ctx.database.session() as db:
        row = ledger.account(db)
        assert row is not None and row.status == "running" and rig.engine.reader(db, row) is rig.engine
        body = view.view(db, rig.ctx, rig.now)
    eve = datetime(2026, 12, 24, 12, tzinfo=UTC)
    assert not [c for c, blocked in rig.engine.schedule_blockers(eve, CONFIG) if blocked and c != "market_status_unknown"]  # OD-66: its published hours, in every version
    assert body["protocol"]["key"] == "SQ-XAU-SCALP-PAPER-07" and body["experiment"]["protocol_sha256"] == version
