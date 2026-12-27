"""A7 decision scorecard: the measurement on synthetic decisions, and the narrow door to live data."""

from __future__ import annotations

import ast
import json
import math
import random
import statistics
from collections.abc import Iterator, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from maq_api import cli
from maq_api.db.models import (
    AgentOutput,
    AnalysisRequest,
    AnalysisRun,
    ConfigAuditEvent,
    FusionDecision,
    MarketSnapshot,
    Operator,
)
from maq_api.db.session import Database
from maq_api.intelligence import counterfactual as cf
from maq_api.intelligence import scorecard as sc
from maq_api.intelligence import scorecard_display as display
from maq_api.intelligence import scorecard_live as live
from maq_api.research.scalp_stats import session_interval
from maq_api.services import scorecard_view, stops
from maq_api.services.analysis import PROBABILITY_EPOCH, PROBABILITY_KEY
from maq_api.services.config_versions import VersionError

T0 = datetime(2025, 11, 3, 10, tzinfo=UTC)  # synthetic; no clock change in the following 100 days
PINNED = "621034c36f4491315a74ef4ca25c19256b49d74bb844832225e5fc0037de2cc4"


def votes(**actions: str | sc.Vote) -> dict[str, sc.Vote]:
    return {k: v if isinstance(v, sc.Vote) else sc.Vote("ok", v, 0.6) for k, v in actions.items()}


def decision(i: int, move: float, *, session: int | None = None, spread: float = 0.2, hour: int = 0,
             exit_spread: float | None = None, trend: int = 0, **actions: Any) -> sc.Decision:  # fmt: skip
    """One decision a session; the price moves by ``move`` at every horizon; ATR 4."""
    t0 = T0 + timedelta(days=i if session is None else session, hours=hour)
    out = 100.0 + move
    wide = spread if exit_spread is None else exit_spread
    return sc.Decision(f"r{i}", t0, 100.0, 100.0 + spread, 4.0, votes(**actions),
                       dict.fromkeys(sc.HORIZONS, (out, out + wide)), trend)  # fmt: skip


# --------------------------------------------------------------------------- the protocol
def test_the_rules_are_fixed_and_consistent() -> None:
    assert sc.protocol_sha256() == PINNED  # a change is a new protocol with its own approval
    assert sc.PROTOCOL["period"]["end"] is None and "2027" not in json.dumps([sc.PROTOCOL, live.SCOPE])  # it waits for no date


def warmed(*rows: sc.Decision, drift: float = 0.0) -> list[sc.Decision]:
    """Behind 20 earlier sessions in which the price moved by ``drift``: the control is known."""
    return [*(decision(-1000 - k, drift, session=-1 - k) for k in range(20)), *rows]


# --------------------------------------------------------------------------- direction
def test_costs_are_paid_on_the_side_that_pays_them() -> None:
    d = decision(0, 2.0, spread=0.2, exit_spread=0.6)
    market = sc.Market(warmed(d))
    buy, sell = market.row(d, 1, 60), market.row(d, -1, 60)
    assert buy is not None and sell is not None
    assert buy.gross == pytest.approx(0.5) and sell.gross == pytest.approx(-0.5)
    assert buy.cost == pytest.approx((0.2 + 0.1) / 4) and sell.cost == pytest.approx((0.6 + 0.1) / 4)


def test_a_sell_in_a_rising_market_is_compared_with_the_rise() -> None:
    """Every earlier session rose 0.5 ATR. A SELL before a fall of 0.25 ATR beat that drift by 0.75 before its cost."""
    d = decision(0, -1.0)
    row = sc.Market(warmed(d, drift=2.0)).row(d, -1, 60)
    assert row is not None and row.control == pytest.approx(-0.5)
    assert row.edge_gross == pytest.approx(0.75) and row.edge_net == pytest.approx(0.75 - 0.3 / 4)


def test_the_hour_is_london_time_and_the_session_the_brokers() -> None:
    summer, winter = datetime(2025, 7, 1, 23, 30, tzinfo=UTC), datetime(2025, 12, 1, 23, 30, tzinfo=UTC)
    made = [sc.Decision("x", t, 100.0, 100.2, 4.0, {}, {}) for t in (summer, winter)]
    assert [d.hour for d in made] == [0, 23]  # British summer time
    assert [d.session for d in made] == ["2025-07-02", "2025-12-02"]  # 17:00 New York starts the next session


def test_the_control_takes_the_drift_away_and_reads_only_earlier_sessions() -> None:
    rising = [decision(i, 2.0 if i != 25 else 50.0, claude="BUY") for i in range(40)]
    market = sc.Market(rising)
    assert market.control(rising[19], 60) is None and market.row(rising[19], 1, 60) is None  # 19 earlier ones: still warming up
    before, own, after = (market.row(rising[i], 1, 60) for i in (20, 25, 26))
    assert before is not None and own is not None and after is not None
    assert before.control == own.control == pytest.approx(0.5)  # neither the later nor its own 12.5
    assert after.control == pytest.approx((25 * 0.5 + 12.5) / 26)
    report = sc.evaluate(rising, resamples=50)
    assert report["warming_up"] == 20 and report["subjects"]["claude"]["direction"]["60"]["votes"] == 20
    longer = sc.Market([*rising, *(decision(i, -9.0) for i in range(40, 60))])
    assert [longer.row(d, 1, 60) for d in rising] == [market.row(d, 1, 60) for d in rising]  # a recorded session never changes


def test_the_control_falls_back_to_every_hour_when_the_hour_is_thin() -> None:
    many = [decision(i, 1.0) for i in range(30)]
    late = [decision(100 + k, 9.0, session=30 + k, hour=5) for k in range(2)]
    market = sc.Market([*many, *late])
    assert market.control(late[0], 60) == pytest.approx(0.25)
    assert market.control(late[1], 60) == pytest.approx((30 * 0.25 + 2.25) / 31)


def test_a_missing_exit_is_counted_and_never_filled() -> None:
    d = sc.Decision("x", T0, 100.0, 100.2, 4.0, votes(gpt="BUY"), {15: (101.0, 101.2), 60: None, 240: None})
    report = sc.evaluate([d], resamples=50)
    assert report["without_outcome"] == {"15": 0, "60": 1, "240": 1}
    assert report["subjects"]["gpt"]["direction"]["60"] == {"votes": 0}
    assert report["subjects"]["gpt"]["frequency"]["actions"]["BUY"] == 1


# --------------------------------------------------------------------------- verdicts
def study(seed: int, edge: float) -> list[sc.Decision]:
    """64 sessions, 10 votes each. deepseek knows the direction in ``edge`` of its votes, gemini is always wrong."""
    r = random.Random(seed)
    out = []
    for k in range(64):
        for j in range(10):
            move = r.gauss(0.0, 4.0)
            right, wrong = ("BUY", "SELL") if move > 0 else ("SELL", "BUY")
            knows = right if r.random() < edge else r.choice(("BUY", "SELL"))
            out.append(decision(1000 * k + j, move, session=k, hour=j, deepseek=knows, gemini=wrong, claude="HOLD",
                                gpt=r.choice(("BUY", "SELL")) if r.random() < 0.1 else "HOLD", fusion="HOLD"))  # fmt: skip
    return out


def test_verdicts_of_an_informed_a_wrong_and_a_silent_agent() -> None:
    report = sc.evaluate(study(1, 0.5), resamples=100)
    found = {s: b["verdict"] for s, b in report["subjects"].items()}
    assert found["deepseek"] == "carries_information" and found["gemini"] == "does_not_pay"
    assert found["claude"] == found["nvidia"] == found["fusion"] == "too_few_sessions" and found["gpt"] == "not_known_yet"
    assert report["subjects"]["claude"]["strength"] is None and report["subjects"]["claude"]["range_at_every_look"] is None


def test_an_agent_that_knows_nothing_is_never_called_informed() -> None:
    for seed in range(12):
        rows = sc.Market(study(seed, 0.0)).rows(lambda d: sc._side(d, "deepseek"), 60)
        assert sc.verdict(rows)["verdict"] in ("not_known_yet", "does_not_pay")


def test_the_boundary_is_the_registered_one_and_grows_with_the_correction() -> None:
    alpha = 0.025 / 6
    by_hand = math.sqrt(50.0 * (1 + 10 / 40) * (math.log(5) + 2 * math.log(1 / (2 * alpha))))
    assert sc.boundary(50.0, 40, alpha) == pytest.approx(by_hand)
    assert sc.boundary(50.0, 40, 0.025) < by_hand and sc.boundary(0.0, 40, alpha) == 0.0 == sc.boundary(5.0, 0, alpha)


def test_daily_looks_do_not_turn_luck_into_a_verdict() -> None:
    """Two years of looking every day at agents that know nothing and pay nothing: fewer false verdicts than one look allows."""
    false = 0
    for seed in range(300):
        r, total, squares = random.Random(seed), 0.0, 0.0
        for k in range(1, 521):
            x = r.gauss(0.0, 1.0)
            total, squares = total + x, squares + x * x
            if k >= 20 and abs(total) >= sc.boundary(squares, k, 0.025):
                false += 1
                break
    assert false / 300 < 0.05


def rows_with(gross: float, control: float, cost: float, sessions: int = 64, per: int = 10, every: float | None = None) -> list[sc.Row]:
    r = random.Random(5)
    return [sc.Row(decision(1000 * k + j, 0.0, session=k), 1, gross + r.gauss(0, 0.05), control, cost, control if every is None else every)
            for k in range(sessions) for j in range(per)]  # fmt: skip


def test_the_verdict_is_about_the_advantage_after_control_and_costs() -> None:
    def verdict(rows: list[sc.Row]) -> str:
        return str(sc.verdict(rows)["verdict"])

    assert verdict(rows_with(0.3, 0.0, 0.1)) == "carries_information"
    assert verdict(rows_with(0.3, 0.0, 0.4)) == "does_not_pay"  # right on average, not after its costs
    assert verdict(rows_with(0.3, 0.3, 0.1)) == "not_known_yet"  # only the drift of that hour: no knowledge, and no loss
    assert verdict(rows_with(0.0, -0.3, 0.1)) == "not_known_yet"  # against the past mean, which did not come back
    assert verdict(rows_with(0.1, 0.0, 0.1)) == "not_known_yet"
    assert verdict(rows_with(0.3, 0.0, 0.1, every=0.3)) == "not_known_yet"  # better than that hour looked, not than the rising market
    assert verdict(rows_with(0.3, 0.0, 0.1, sessions=19)) == "too_few_sessions"


def test_an_agent_that_sizes_its_answers_by_its_own_day_is_not_informed() -> None:
    """Prices are random. The agent takes a side by the date, bets just enough to end the day a little ahead and then says 0.50: many small
    winning sessions, a few large losing ones. Session totals alone call it informed; its single answers do not."""
    fooled = informed = 0
    for seed in range(30):
        r = random.Random(seed)
        rows: list[tuple[sc.Decision, tuple[float, ...]]] = []
        for k in range(150):
            ahead = 0.0
            for j in range(20):
                stake = max(0.0, min(1.0, (0.2 - ahead) / 0.8))
                won = stake * r.gauss(0.0, 0.5)
                ahead += won
                rows.append((decision(1000 * k + j, 0.0, session=k, hour=j), (won,)))
        informed += sc._anytime(rows, "up", "down", tracks=1)["verdict"] == "up"
        total = squares = 0.0
        crossed = False
        for k in range(150):
            day = sum(v[0] for d, v in rows[20 * k : 20 * k + 20])
            total, squares = total + day, squares + day * day
            crossed |= k >= 19 and total >= sc.boundary(squares, k + 1, 0.025 / sc.TESTS)
        fooled += crossed
    assert fooled >= 3 and informed == 0


def test_overlapping_answers_are_counted_together() -> None:
    at = [T0 + timedelta(minutes=m) for m in (0, 20, 40, 60, 80, 300)]
    assert sc._at_once(at) == 3 and sc._at_once(at[::3]) == 1 and sc._at_once([]) == 0


def test_a_call_against_the_past_mean_is_not_knowledge() -> None:
    """Prices are random. The agent knows only the control, whose error is therefore no surprise: one sum alone calls it informed."""
    fooled = informed = 0
    for seed in range(12):
        r = random.Random(seed)
        plain = [decision(1000 * k + j, r.gauss(0.0, 4.0), spread=-0.1, session=k, hour=j) for k in range(150) for j in range(10)]
        market = sc.Market(plain)
        rows = [replace(x, cost=0.0) for x in market.rows(lambda d, m=market: -1 if (m.control(d, 60) or 0.0) > 0 else 1, 60)]
        informed += sc.verdict(rows)["verdict"] == "carries_information"
        days: dict[str, float] = {}
        for x in rows:
            days[x.decision.session] = days.get(x.decision.session, 0.0) + x.edge_net
        fooled += sum(days.values()) >= sc.boundary(sum(v * v for v in days.values()), len(days), 0.025 / 6)
    assert fooled >= 6 and informed == 0


def test_buying_at_the_hours_that_look_weak_in_a_rising_market_is_not_knowledge() -> None:
    """The price rises steadily and every hour is alike. The agent buys only where the past mean of the hour is below that of every hour:
    weak by chance. The first control and the plain result alone call it informed; the control over every hour does not."""
    fooled = informed = 0
    for seed in range(16):
        r = random.Random(seed)
        plain = [decision(1000 * k + j, r.gauss(2.0, 4.0), spread=0.0, session=k, hour=j) for k in range(200) for j in range(10)]
        market = sc.Market(plain, costs={"slippage_per_side": 0.0, "commission": 0.0})
        rows = market.rows(lambda d, m=market: int((m.control(d, 60) or 0.0) < (m.every_hour(d, 60) or 0.0)), 60)
        informed += sc.verdict(rows)["verdict"] == "carries_information"
        fooled += sc.verdict([replace(x, every_hour=x.control) for x in rows])["verdict"] == "carries_information"
    assert fooled >= 2 and informed == 0


def test_a_move_that_had_not_ended_is_not_part_of_the_control() -> None:
    early = [decision(i, 1.0, session=i // 4, hour=i % 4) for i in range(80)]
    late = decision(500, 90.0, session=20, hour=11)  # 21:00 UTC; its 240 minutes end at 01:00, in the next session
    soon, after = decision(501, 1.0, session=20, hour=13), decision(502, 1.0, session=20, hour=16)  # 23:00 and 02:00
    assert late.session != soon.session == after.session
    market = sc.Market([*early, late, soon, after])
    assert market.control(soon, 240) == pytest.approx(0.25) and market.control(after, 240) == pytest.approx((80 * 0.25 + 22.5) / 81)
    assert market.control(soon, 60) == pytest.approx((80 * 0.25 + 22.5) / 81)


def test_a_verdict_names_its_session_and_stands_until_the_other_side_is_reached() -> None:
    good = rows_with(0.3, 0.0, 0.1, sessions=30)
    first = sc.verdict(good)
    assert first["since"] == sorted({r.decision.session for r in good})[first_look(first)] and first["strength"] > 1
    fading = good + [replace(r, decision=replace(r.decision, t0=r.decision.t0 + timedelta(days=30), session=""), gross=-0.05)
                     for r in rows_with(0.3, 0.0, 0.1, sessions=30)]  # fmt: skip
    later = sc.verdict(fading)
    assert (later["verdict"], later["since"]) == (first["verdict"], first["since"]) and later["strength"] < 1
    low, high = later["range_at_every_look"]
    assert low < later["edge_net_atr"] < high
    lost = good + [replace(r, decision=replace(r.decision, t0=r.decision.t0 + timedelta(days=30), session=""), gross=-1.0)
                   for r in rows_with(0.3, 0.0, 0.1, sessions=60)]  # fmt: skip
    assert sc.verdict(lost)["verdict"] == "does_not_pay" and sc.verdict(lost)["since"] > first["since"]


def first_look(found: dict[str, Any]) -> int:
    assert found["sessions"] >= 20
    return 19  # an advantage this clear is seen at the first look that may judge


def test_day_week_and_month_describe_and_add_up() -> None:
    rows = {"gpt": rows_with(0.3, 0.0, 0.1, sessions=64)}
    seen = sc.views(rows)
    assert {k: len(v) for k, v in seen.items()} == {"day": 10, "week": 8, "month": 3}
    assert sum(b["subjects"]["gpt"]["calls"] for b in seen["month"]) == 640
    assert [b["from"] for b in seen["month"]] == ["2025-11", "2025-12", "2026-01"]
    assert all(date.fromisoformat(b["from"]).weekday() == 0 for b in seen["week"])
    day, month = seen["day"][-1]["subjects"]["gpt"], seen["month"][1]["subjects"]["gpt"]
    assert day["edge_net_atr"]["ci_low"] is None and day["edge_net_atr"]["n"] == 10  # one session has no interval
    assert month["edge_net_atr"]["ci_low"] < 0.2 < month["edge_net_atr"]["ci_high"] and "verdict" not in json.dumps(seen)


def test_the_interval_of_sessions_covers_what_it_claims() -> None:
    hits = 0
    for seed in range(400):
        r = random.Random(seed)
        rows = [(str(k), day + r.gauss(0, 1)) for k in range(12) for day in [r.gauss(0, 1)] for _ in range(5)]
        found = session_interval(rows)
        hits += found["ci_low"] <= 0 <= found["ci_high"]
    assert 0.92 <= hits / 400 <= 0.98
    always = session_interval([(str(k), 1.0) for k in range(10)])
    assert always["ci_high"] == 1.0 and 0.6 < always["ci_low"] < 0.8
    never = session_interval([(str(k), 0.0) for k in range(10)])
    assert never["ci_low"] == 0.0 and never["ci_high"] == pytest.approx(1 - always["ci_low"])
    assert session_interval([])["estimate"] is None and session_interval([("a", 1.0)] * 9)["ci_low"] is None


def test_an_agent_is_judged_over_all_its_versions_and_each_is_described() -> None:
    def vote(i: int, side: str) -> sc.Vote:
        return sc.Vote("ok", side, 0.6, version="old" if i < 30 else "new" if i < 60 else "last")

    rows = []
    for i in range(64):
        for j in range(4):
            right = i >= 30 or j % 2 == 0  # the old version was right half of the time
            rows.append(decision(100 * i + j, 4.0, session=i, hour=j, trend=0, gpt=vote(i, "BUY" if right else "SELL"),
                                 claude=vote(i, "HOLD")))  # fmt: skip
    block = sc.evaluate(rows, resamples=200)["subjects"]
    found = block["gpt"]["versions"]
    assert block["gpt"]["direction"]["60"]["votes"] == 256 - 20  # only the first five sessions, which warm the control up
    assert (found["count"], found["latest"], found["latest_share_of_votes"]) == (3, "last", round(16 / 236, 4))
    old, new, last = found["each"]
    assert [v["version"] for v in found["each"]] == ["old", "new", "last"] and (old["votes"], old["sessions"]) == (100, 25)
    assert old["hit_rate"]["estimate"] == 0.5 and new["hit_rate"]["estimate"] == 1.0
    assert last["votes"] == 16 and "hit_rate" not in last and "edge_net_atr" not in last  # too few to describe
    assert "p_le_zero" not in json.dumps(found)
    back = [*rows, *(decision(7000 + j, 4.0, session=64, hour=j, gpt=vote(0, "BUY")) for j in range(2))]
    again = sc.evaluate(back, resamples=20)["subjects"]["gpt"]["versions"]
    assert again["latest"] == "old" and again["count"] == 3  # the one in use at the end, not the last new one
    few = [decision(100 * i + j, 4.0, session=i, hour=j, gpt="BUY") for i in range(23) for j in range(6)]
    assert "hit_rate" not in sc.evaluate(few, resamples=20)["subjects"]["gpt"]["versions"]["each"][0]  # 114 calls, 19 sessions
    held = block["claude"]["versions"]
    assert [v["answers"] for v in held["each"]] == [120, 120, 16] and held["latest_share_of_votes"] is None


def stated(seed: int, know: float, sessions: int = 90) -> list[sc.Decision]:
    """Ten answers a session, all HOLD, each with a probability; ``know``: how often its side is the right one."""
    rng = random.Random(seed)
    out = []
    for k in range(sessions * 10):
        move = rng.gauss(0, 2)
        up = (move > 0) == (rng.random() < know)
        out.append(decision(k, move, session=k // 10, hour=k % 10, gpt=sc.Vote("ok", "HOLD", 0.3, p_up=0.65 if up else 0.35)))
    return out


def test_the_probability_shows_a_skill_without_a_single_call() -> None:
    good, luck, bad = (sc.skill(sc.Market(stated(3, know)), "gpt", 200) for know in (0.65, 0.5, 0.35))
    assert good["verdict"] == "knows_direction" and good["since"] and good["skill_atr"] > 0
    assert luck["verdict"] == "not_known_yet" and bad["verdict"] == "wrong_direction"
    assert good["brier"] < good["brier_of_the_base_probability"] and good["better_than_the_base_by"]["ci_low"] > 0
    assert good["brier_skill"] > 0 > bad["brier_skill"] and good["calibration_gap"] < 0.05 < bad["calibration_gap"]
    assert good["distinct_values"] == 2 and [b["stated"] for b in good["calibration"]] == [0.35, 0.65]
    assert good["answers"] == good["with_probability"] == 900 and good["measured"] == 880  # the first two sessions warm up
    assert good["calls_on_the_stated_side"] == [0, 0]


def test_the_base_probability_is_what_earlier_sessions_did() -> None:
    said = sc.Vote("ok", "SELL", 0.6, p_up=0.9)
    d = decision(0, 1.0, gpt=said)
    market = sc.Market([replace(x, votes={"gpt": said}) for x in warmed(d, drift=2.0)])
    assert market.rises(d, 60) == 1.0 and market.rises(market.decisions[0], 60) is None
    got = sc.skill(market, "gpt", 50)
    assert got["brier"] == pytest.approx(0.01) and got["brier_of_the_base_probability"] == 0.0 and got["brier_skill"] is None
    assert got["calls_on_the_stated_side"] == [0, 21]  # it sold and said "up"


def test_always_up_in_a_rising_market_is_no_skill() -> None:
    rng = random.Random(5)
    rows = [decision(k, rng.gauss(1.0, 2), session=k // 10, hour=k % 10, gpt=sc.Vote("ok", "HOLD", 0.3, p_up=0.8)) for k in range(1500)]
    got = sc.skill(sc.Market(rows), "gpt", 50)
    assert got["skill_plain_atr"] > 0.1 and got["verdict"] == "not_known_yet"


def test_always_up_when_a_rise_begins_is_luck_and_not_skill() -> None:
    rng = random.Random(6)
    rows = [decision(k, rng.gauss(0.0 if k < 700 else 1.0, 2), session=k // 10, hour=k % 10, gpt=sc.Vote("ok", "HOLD", 0.3, p_up=0.8)) for k in range(1500)]
    got = sc.skill(sc.Market(rows), "gpt", 50)
    assert min(got["skill_atr"], got["skill_every_hour_atr"], got["skill_plain_atr"]) > 0.05  # the first three sums would believe it
    assert got["skill_without_its_lean_atr"] == pytest.approx(0) and got["verdict"] == "not_known_yet"


def test_an_answer_without_a_probability_is_counted_and_never_filled() -> None:
    said = sc.Vote("ok", "HOLD", p_up=0.6)
    before = [replace(x, votes={"gpt": said}) for x in warmed()]
    rows = [*before, decision(0, 1.0, gpt="HOLD"), decision(1, 1.0, gpt=sc.Vote("invalid")), decision(2, 1.0, gpt=said)]
    got = sc.skill(sc.Market(rows), "gpt", 50)
    assert (got["answers"], got["with_probability"], got["measured"]) == (22, 21, 1) and got["verdict"] == "too_few_sessions"
    none = sc.skill(sc.Market(warmed(decision(0, 1.0, gpt="BUY"))), "gpt", 50)
    assert none["measured"] == 0 and "brier" not in none


def test_eleven_tests_share_the_error() -> None:
    assert sc.TESTS == 11 and "11 tests" in sc.PROTOCOL["statistics"]["correction"]


def test_no_figure_carries_a_p_value() -> None:
    assert "p_le_zero" not in json.dumps(sc.evaluate(study(2, 0.3), resamples=60))


# --------------------------------------------------------------------------- confidence, HOLD, plan
def test_confidence_is_scored_against_the_direction() -> None:
    rows = [decision(i, 1.0 if i % 10 < 8 else -1.0, claude=sc.Vote("ok", "BUY", 0.8)) for i in range(100)]
    out = sc.confidence(sc.Market(rows).rows(lambda d: 1, 60), "claude")
    assert out["brier"] == out["brier_of_the_base_rate"] == pytest.approx(0.16) and out["skill"] == 0.0
    assert out["calibration_gap"] == 0.0 and out["rank_correlation_with_edge"] is None
    ranked = [decision(i, float(i - 50), claude=sc.Vote("ok", "BUY", i / 100)) for i in range(100)]
    assert sc.confidence(sc.Market(ranked).rows(lambda d: 1, 60), "claude")["rank_correlation_with_edge"] > 0.99


def test_a_good_hold_is_seen_by_calm_after_it_and_by_the_losses_it_avoided() -> None:
    rows = []
    for i in range(60):
        calm = i % 2 == 0
        rows.append(decision(i, -0.4 if calm else 8.0, claude="HOLD" if calm else "BUY", gemini="BUY", gpt="HOLD"))
    out = sc.hold_quality(sc.Market(warmed(*rows)), "claude", 200)
    assert out["holds"] == 30 and out["difference_atr"]["ci_high"] < 0
    assert out["calls_of_others_not_joined"]["votes"] == 30
    assert out["calls_of_others_not_joined"]["edge_net_atr"]["estimate"] < 0


def test_a_plan_is_a_simulation_of_its_own_and_can_disagree_with_the_direction() -> None:
    """The price falls through the stop and ends the hour higher: right direction, losing plan."""
    bars = tuple(cf.Bar(T0 + timedelta(minutes=m), p, p, p, p) for m in range(60) for p in [98.0 if m < 5 else 103.0])
    vote = sc.Vote("ok", "BUY", 0.7, stop=1.0, target=5.0, ttl_minutes=60)
    d = sc.Decision("p", T0, 100.0, 100.2, 4.0, votes(gpt=vote), {15: None, 60: (103.0, 103.2), 240: None}, 0, bars)
    report = sc.evaluate(warmed(d), resamples=50)["subjects"]["gpt"]
    assert report["direction"]["60"]["hit_rate"]["estimate"] == 1.0
    assert report["plan"]["exits"] == {"stop": 1} and report["plan"]["net_r"]["estimate"] < -1.0
    assert "not a PAPER or real trade" in report["plan"]["kind"]
    no_plan = sc.evaluate([decision(0, 1.0, gpt="BUY")], resamples=50)["subjects"]["gpt"]["plan"]
    assert no_plan["plans"] == 0 and no_plan["skipped"] == {"no_usable_plan": 1}


def test_a_plan_pays_the_spread_and_counts_when_it_ends_before_a_gap() -> None:
    def plan(prices: list[float], ttl: float = 240) -> dict[str, Any]:
        bars = tuple(cf.Bar(T0 + timedelta(minutes=m), p, p, p, p) for m, p in enumerate(prices))
        vote = sc.Vote("ok", "BUY", 0.7, stop=1.0, target=2.0, ttl_minutes=ttl)
        d = sc.Decision("p", T0, 100.0, 100.5, 4.0, votes(gpt=vote), dict.fromkeys(sc.HORIZONS), 0, bars)
        return dict(sc.evaluate([d], resamples=50)["subjects"]["gpt"]["plan"])

    # bought at 100.55: 99.6 is within the stop without the spread and beyond it with the spread
    assert plan([99.5] * 90)["exits"] == {"stop": 1}  # 90 of 240 minutes, ended in the first
    assert plan([100.5] * 5 + [103.0])["exits"] == {"target": 1}
    assert plan([100.5] * 90)["skipped"] == {"not_enough_minutes": 1}  # nobody knows how it ended
    assert plan([])["skipped"] == {"not_enough_minutes": 1}
    assert plan([100.5] * 60, ttl=60)["exits"] == {"horizon": 1}


# --------------------------------------------------------------------------- fusion and pairs
def majority(signals: list[dict[str, Any]]) -> str:
    n = [s["action"] for s in signals]
    return "BUY" if n.count("BUY") >= 2 else "SELL" if n.count("SELL") >= 2 else "HOLD"


def with_payload(i: int, move: float, fused: str, **actions: str) -> sc.Decision:
    own = {k: sc.Vote("ok", a, 0.6, payload={"action": a}) for k, a in actions.items()}
    return decision(i, move, fusion=fused, **own)


def test_the_contribution_of_an_agent_is_the_signal_it_makes_or_breaks() -> None:
    rows = [with_payload(i, 4.0, "BUY", claude="BUY", gemini="BUY", gpt="HOLD") for i in range(5)]
    rows += [with_payload(10 + i, 4.0, "BUY", claude="BUY", gemini="BUY", gpt="BUY") for i in range(3)]
    rows += [with_payload(20, 4.0, "SELL", claude="BUY", gemini="BUY", gpt="BUY")]  # the replay disagrees
    out = sc.fusion_contribution(sc.Market(rows), lambda _: majority, 50)
    assert out["decisions"] == 8 and out["not_reproduced"] == 1
    assert out["agents"]["claude"]["counts"] == {"only_with": 5, "unchanged": 3}
    assert out["agents"]["gpt"]["counts"] == {"unchanged": 8} and out["agents"]["nvidia"]["counts"] == {}
    assert sc.fusion_contribution(sc.Market(rows), None, 50)["available"] is False


def test_each_decision_is_fused_again_under_its_own_rules() -> None:
    def unanimous(signals: list[dict[str, Any]]) -> str:
        return str(signals[0]["action"]) if len({s["action"] for s in signals}) == 1 and len(signals) > 2 else "HOLD"

    rules = {"a": majority, "b": unanimous}
    rows = [replace(with_payload(i, 4.0, "BUY", claude="BUY", gemini="BUY", gpt="BUY"), rules={"id": k})
            for i, k in enumerate(["a", "b", "b", "gone"])]  # fmt: skip
    out = sc.fusion_contribution(sc.Market(rows), lambda r: rules.get(r["id"]), 50)
    assert out["decisions"] == 3 and out["rules_not_available"] == 1 and out["not_reproduced"] == 0
    assert out["agents"]["gpt"]["counts"] == {"unchanged": 1, "only_with": 2}


def test_a_replay_that_fails_is_counted_and_costs_nothing_else() -> None:
    def fuse(signals: list[dict[str, Any]]) -> str:
        if len(signals) == 2:
            raise KeyError("weights")
        return majority(signals)

    def replay(rules: Mapping[str, Any]) -> sc.Fuse:
        if rules.get("broken"):
            raise ValueError("unknown key")
        return fuse

    good = with_payload(0, 4.0, "BUY", claude="BUY", gemini="BUY", gpt="BUY")
    rows = [good, replace(good, run_id="x", rules={"broken": 1}), with_payload(2, 4.0, "BUY", claude="BUY", gemini="BUY")]
    out = sc.fusion_contribution(sc.Market(rows), replay, 50)
    assert (out["decisions"], out["rules_not_available"], out["not_reproduced"]) == (1, 1, 1)
    assert out["agents"]["gpt"]["counts"] == {"not_replayable": 1}


def test_a_signal_an_agent_prevented_is_measured_as_the_signal_it_would_have_been() -> None:
    def veto(signals: list[dict[str, Any]]) -> str:
        return "HOLD" if any(s.get("veto") for s in signals) else majority(signals)

    own = {"claude": "BUY", "gemini": "BUY"}
    d = decision(0, -4.0, fusion="HOLD", gpt=sc.Vote("ok", "HOLD", payload={"action": "HOLD", "veto": True}),
                 **{k: sc.Vote("ok", a, payload={"action": a}) for k, a in own.items()})  # fmt: skip
    out = sc.fusion_contribution(sc.Market(warmed(d)), lambda _: veto, 50)["agents"]["gpt"]
    assert out["counts"] == {"only_without": 1} and out["edge_net_atr"]["only_without"]["estimate"] < 0
    own = {"claude": "SELL", "gemini": "SELL"}
    d = decision(0, -4.0, fusion="HOLD", gpt=sc.Vote("ok", "HOLD", payload={"action": "HOLD", "veto": True}),
                 **{k: sc.Vote("ok", a, payload={"action": a}) for k, a in own.items()})  # fmt: skip
    out = sc.fusion_contribution(sc.Market(warmed(d)), lambda _: veto, 50)["agents"]["gpt"]
    assert out["edge_net_atr"]["only_without"]["estimate"] == pytest.approx(1.0 - 0.3 / 4)


def test_a_turned_signal_is_its_own_group() -> None:
    def leader(signals: list[dict[str, Any]]) -> str:
        return str(signals[0]["action"])

    d = decision(0, 4.0, fusion="BUY", **{k: sc.Vote("ok", a, payload={"action": a})
                                          for k, a in {"claude": "BUY", "deepseek": "SELL"}.items()})  # fmt: skip
    out = sc.fusion_contribution(sc.Market(warmed(d)), lambda _: leader, 50)["agents"]
    assert out["claude"]["counts"] == {"flipped": 1} and out["deepseek"]["counts"] == {"unchanged": 1}
    assert out["claude"]["edge_net_atr"]["flipped"]["estimate"] == pytest.approx(1.0 - 0.3 / 4)


def test_the_error_correlation_reads_only_moments_both_called() -> None:
    """Where both call they err apart; a HOLD is no error, whatever the other did."""
    rows = [decision(i, 1.0, claude="BUY" if i % 2 else "SELL", gpt="SELL" if i % 2 else "BUY") for i in range(40)]
    rows += [decision(100 + i, 1.0, claude="HOLD", gpt="HOLD") for i in range(400)]
    found = next(p for p in sc.pairs(sc.Market(rows)) if p["pair"] == ["claude", "gpt"])
    assert found["both_called"] == 40 and found["error_correlation"] == -1.0 and found["same_side"] == 0.0


def test_pairs_tell_copies_from_independent_agents() -> None:
    r = random.Random(4)
    rows = []
    for i in range(400):
        a, b = r.choice(("BUY", "SELL")), r.choice(("BUY", "SELL"))
        rows.append(decision(i, r.gauss(0, 4), claude=a, gemini=a, gpt=b))
    found = {tuple(p["pair"]): p for p in sc.pairs(sc.Market(rows))}
    copy, apart = found[("claude", "gemini")], found[("claude", "gpt")]
    assert copy["same_side"] == copy["error_correlation"] == copy["agreement_beyond_chance"] == 1.0
    assert abs(apart["error_correlation"]) < 0.2 and abs(apart["agreement_beyond_chance"]) < 0.2
    assert found[("claude", "nvidia")] == {"pair": ["claude", "nvidia"], "decisions": 0, "both_called": 0}


# --------------------------------------------------------------------------- the data gate, offline
def dataset(t0: datetime, source: str = "synthetic", **more: Any) -> dict[str, Any]:
    return {"instrument": "XAUUSD", "source": source, "decisions": [
        {"run_id": "a", "t0": t0.isoformat(), "bid": 100.0, "ask": 100.2, "atr": 4.0,
         "votes": {"gpt": {"status": "ok", "action": "BUY", "confidence": 0.6}},
         "exits": {"15": [101, 101.2], "60": [102, 102.2], "240": None}}], **more}  # fmt: skip


def test_the_offline_command_takes_synthetic_data_and_refuses_the_protected_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "d.json"
    path.write_text(json.dumps(dataset(T0)))
    assert cli.main(["a7", "scorecard", "--input", str(path)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["warming_up"] == 1 and shown["subjects"]["gpt"]["frequency"]["actions"]["BUY"] == 1 and shown["data"]["source"] == "synthetic"
    protected = dataset(datetime(2026, 12, 1, tzinfo=UTC), "authorized_dev", authorization_ref="X")
    path.write_text(json.dumps(protected))
    assert cli.main(["a7", "scorecard", "--input", str(path)]) == 3
    assert cli.main(["a7", "scorecard-protocol"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["od07_decision"] == live.OD07_DECISION and shown["protocol_sha256"] == sc.protocol_sha256()


# --------------------------------------------------------------------------- the live reader (synthetic rows only)
@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 's.db'}")
    database.upgrade()
    with database.session() as s:
        s.add(Operator(username="op", password_hash="x", role="admin", totp_enabled_at=T0))
    yield database
    database.engine.dispose()


VERSIONS = dict.fromkeys(sc.AGENTS, "p1")


def buy_only(signals: list[dict[str, Any]]) -> str:
    return "BUY" if len(signals) >= 5 else "HOLD"


def RULES(rules: Mapping[str, Any]) -> sc.Fuse | None:
    return buy_only if rules["fusion_config_sha256"] in ("f", "f2") else None


def bars_before(at: datetime, closes: list[float], minutes: int = 15, size: float = 4.0) -> list[dict[str, Any]]:
    """Completed bars that end at ``at``; every true range is ``size`` while the closes move by less."""
    first = at - timedelta(minutes=minutes * len(closes))
    return [{"time": (first + timedelta(minutes=minutes * k)).isoformat(), "open": c, "high": c + size / 2,
             "low": c - size / 2, "close": c} for k, c in enumerate(closes)]  # fmt: skip


def add_run(s: Any, i: int, at: datetime, *, trigger: str = "schedule", models: dict[str, str] | None = None,
            fields: tuple[str, ...] = (), actions: dict[str, str] | None = None, failed: tuple[str, ...] = (),
            snap: dict[str, Any] | None = None, config: dict[str, Any] | None = None, epoch: str = "e/1",
            patch: dict[str, Any] | None = None, simulated: bool = False, server: str | None = "Demo",
            closes: list[float] | None = None, body: dict[str, Any] | None = None,
            timeframe: str = "M15", completed: bool = True, p_up: dict[str, Any] | None = None) -> str:  # fmt: skip
    """``snap``, ``config``: changed parts of the record. A failed agent is stored as ``ingest`` stores it."""
    rates = bars_before(at, closes or [100.0] * 10 + [100.0 + k / 2 for k in range(5)])
    seen = {"levels": {"atr14": 4.0}, "stop_units": {"pip_size": 0.01}, "rates": rates, **dict.fromkeys(fields, 1)}
    prov = {"request_epoch": epoch, "code": {"commit": "c1"}, "ai_profile": {"fusion_patch": patch},
            "config": {"fusion_config_sha256": "f", "decision_epoch": "five", "risk_config_sha256": "k"} | (config or {}),
            "market_data": {"broker_server": server},
            "decision_snapshot": {"body": seen | (body or {}), "prompt_sha256": VERSIONS, "output_schema_sha256": "s",
                                  "request_format_by_agent": {a: {"context": "standard"} for a in sc.AGENTS}} | (snap or {})}  # fmt: skip
    rid = f"run{i}"
    s.add(AnalysisRequest(id=f"q{i}", instrument="XAUUSD", timeframe=timeframe, mode="research", state="completed", agents={},
                          provenance={"trigger": {"kind": trigger}}))  # fmt: skip
    s.add(AnalysisRun(id=rid, source_key=rid, source="operator", data_origin="live", instrument="XAUUSD",
                      timeframe=timeframe, started_at=at,
                      completed_at=at + timedelta(seconds=30) if completed else None, status="completed",
                      request_id=f"q{i}", simulated=simulated, provenance=prov))  # fmt: skip
    s.flush()
    for a in failed:
        s.add(AgentOutput(run_id=rid, agent_id=a, status="timeout", error="timeout"))
    for a in set(sc.AGENTS) - set(failed):
        act = (actions or {}).get(a, "BUY")
        s.add(AgentOutput(run_id=rid, agent_id=a, model=(models or {}).get(a, "m1"), status="ok", action=act,
                          confidence=0.6, stop_loss_pips=300, take_profit_pips=600,
                          payload={"action": act, "ttl_minutes": 60} | ({PROBABILITY_KEY: p_up[a]} if a in (p_up or {}) else {})))  # fmt: skip
    s.add(FusionDecision(run_id=rid, instrument="XAUUSD", action="BUY"))
    s.flush()
    return rid


def add_quotes(s: Any, at: datetime, minutes: int, price: float = 100.0, step: float = 0.01) -> None:
    for k in range(minutes * 2):
        t = at + timedelta(seconds=30 * k)
        s.add(MarketSnapshot(instrument="XAUUSD", bid=price + step * k, ask=price + step * k + 0.2, quote_time=t,
                             observed_at=t, source="mt5-gateway", data_origin="live", broker_server="Demo"))  # fmt: skip


@pytest.fixture
def decided(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "OD07_DECISION", "test only")


KEEP = live.MIN_RETENTION
NOW = datetime(2027, 1, 4, 12, tzinfo=UTC)  # a Monday; the first measured session is Tuesday's
FROM = datetime(2027, 1, 4, 22, tzinfo=UTC)
DAY = timedelta(days=1)


def test_the_decision_covers_this_protocol_only_and_opens_nothing_else() -> None:
    """Another protocol needs another decision of the operator: never edit the sha here to make a change pass."""
    assert live.OD07_DECISION is not None and live.OD07_DECISION.endswith(f"protocol {sc.protocol_sha256()}")
    assert cf.FORWARD_DATA_POLICY is None


def test_nothing_is_read_before_the_registration(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "_decision", lambda *a: pytest.fail("a quote was read"))
    with db.session() as s:
        add_run(s, 1, NOW + DAY)
        for call in (lambda: live.update(s, "op", NOW + 9 * DAY, None), lambda: live.report(s, None)):
            with pytest.raises(live.ScorecardClosed, match="not registered"):
                call()


def test_without_a_decision_the_live_side_is_closed(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "OD07_DECISION", None)
    monkeypatch.setattr(live, "_decision", lambda *a: pytest.fail("a quote was read"))
    with db.session() as s:
        add_run(s, 1, NOW + DAY)
        for call in (lambda: live.register(s, "op", NOW, KEEP, None), lambda: live.update(s, "op", NOW + 9 * DAY, None),
                     lambda: live.report(s, None)):  # fmt: skip
            with pytest.raises(live.ScorecardClosed, match="OD-07 is open"):
                call()
        shown = live.status(s, NOW + 2 * DAY, KEEP)
        assert shown["registered"] is False and shown["last_7_days"]["decisions"] == 1 and "from" not in shown


def test_the_registration_happens_once_and_needs_no_date_and_no_version(db: Database, decided: None) -> None:
    def register(at: datetime = NOW, keep: int = KEEP) -> dict[str, Any]:
        return live.register(s, "op", at, keep, RULES)

    with db.session() as s:
        with pytest.raises(live.ScorecardClosed, match="keeps 900000 rows"):
            register(keep=900_000)
        with pytest.raises(live.ScorecardClosed, match="no scheduled run"):
            register()
        add_run(s, 1, NOW - timedelta(hours=3), trigger="manual")
        with pytest.raises(live.ScorecardClosed, match="no scheduled run"):
            register()
        add_run(s, 2, NOW - timedelta(hours=2), failed=("nvidia",))  # an agent may be missing
        done = register()
        assert done["checked_run"] == "run2" and "agents" not in done and done["from"] == FROM.isoformat()
        with pytest.raises(live.ScorecardClosed, match="already registered"):
            register()
        with pytest.raises(VersionError, match="version"):  # a second writer that passed the check above
            live._write(s, "op", "register", "register", {"other": 1})


@pytest.mark.parametrize(("change", "code"), [
    ({"body": {"stop_units": {}}}, "no_pip_size"), ({"body": {"rates": []}}, "no_usable_bars"), ({"server": None}, "no_broker_server"),
    ({"config": {"fusion_config_sha256": "lost"}}, "fusion_rules_not_replayable")])  # fmt: skip
def test_a_change_that_would_break_the_reading_is_refused_at_the_start_and_shown_afterwards(
    db: Database, decided: None, change: dict[str, Any], code: str
) -> None:
    with db.session() as s:
        add_run(s, 0, NOW - timedelta(hours=2), **change)
        with pytest.raises(live.ScorecardClosed, match=code):
            live.register(s, "op", NOW, KEEP, RULES)
        add_run(s, 1, NOW - timedelta(hours=1))
        live.register(s, "op", NOW, KEEP, RULES)
        shown = live.status(s, NOW, KEEP, RULES)["last_7_days"]["unreadable_runs"]
        assert {k for k, n in shown.items() if n} == {code} and shown[code] == 1


def prepared(s: Any) -> None:
    """Tuesday's session: four measured runs (one without a quote), three that are not. Wednesday's: one run."""
    add_run(s, 0, NOW - timedelta(hours=1))
    live.register(s, "op", NOW, KEEP, RULES)
    add_quotes(s, NOW, 1)
    add_run(s, 9, NOW + timedelta(hours=1))  # still Monday's session: before the measurement
    at = FROM + timedelta(hours=10)
    add_run(s, 1, at)
    add_run(s, 2, at + timedelta(minutes=20), models={"nvidia": "other"})
    add_run(s, 3, at + timedelta(minutes=40), trigger="manual")
    add_run(s, 4, at + timedelta(minutes=50), fields=("events",))
    add_run(s, 6, at + timedelta(minutes=55), simulated=True)
    add_quotes(s, at, 330)
    add_run(s, 7, at + timedelta(hours=9))  # no quote after it
    add_run(s, 5, at + DAY)
    add_quotes(s, at + DAY, 260)


def test_every_session_is_recorded_once_when_it_is_over_and_the_report_can_be_read_any_time(db: Database, decided: None) -> None:
    with db.session() as s:
        prepared(s)
        over = FROM + DAY + live.TAIL
        assert live.update(s, "op", over + timedelta(minutes=4), RULES)["recorded"] == []  # its last exit is not over
        shown = live.status(s, over + timedelta(minutes=5), KEEP, RULES)
        assert shown["sessions_waiting"] == ["2027-01-05"] and shown["waiting_beyond_the_quote_history"] == []
        assert "bid" not in json.dumps(shown) and "edge" not in json.dumps(shown)
        first = live.update(s, "op", over + timedelta(minutes=5), RULES)
        assert first["recorded"] == [{"session": "2027-01-05", "runs": 4, "without_result": 1}]
        early = live.report(s, RULES)
        assert live.update(s, "op", over + DAY + timedelta(hours=1), RULES)["recorded"][0]["session"] == "2027-01-06"
        assert live.update(s, "op", over + DAY + timedelta(hours=1), RULES) == {"recorded": [], "failed": [], "sessions_recorded": 2}
        report = live.report(s, RULES)
        kept = live._record(s, "session-2027-01-05")
    assert early["sessions_recorded"] == ["2027-01-05"] and report["sessions_recorded"] == ["2027-01-05", "2027-01-06"]
    assert (report["scheduled_runs"], report["runs_without_result"], report["decisions"]) == (5, 1, 4)
    assert report["runs_left_out"] == {"trigger manual": 1, "simulated": 1} and not any(report["unreadable_runs"].values())
    assert report["context_seen"] == {"code_commit": {"c1": 5}, "risk_config_sha256": {"k": 5}}
    nvidia = report["versions_seen"]["nvidia"]
    assert [(v["answers"], v["came_back"], v["changed"]) for v in nvidia] == [
        (3, 1, []), (1, 0, ["model"]), (1, 0, ["model", "snapshot_fields"])]  # fmt: skip
    assert report["subjects"]["claude"]["plan"]["plans"] == 4 and report["subjects"]["claude"]["versions"]["count"] == 2
    assert report["fusion_contribution"]["agents"]["gpt"]["counts"] == {"only_with": 4}
    assert kept is not None and kept["runs"][0]["exits"]["60"][0] == pytest.approx(120 * 0.01 / 4)
    text = json.dumps(kept["runs"])
    assert "100." not in text and "101." not in text  # no price is kept


def test_the_probability_is_recorded_with_the_answer_and_counted_without_a_price(db: Database, decided: None) -> None:
    said = {"claude": 0.62, "gpt": 0.5, "gemini": "0.7", "deepseek": 7}  # two are no probability, one agent gave none
    asked = f"e/1+{PROBABILITY_EPOCH}"
    with db.session() as s:
        add_run(s, 0, NOW - timedelta(hours=1), epoch=asked, p_up=said)
        add_run(s, 1, NOW - timedelta(hours=2))  # an earlier request: not asked, so not counted as missing
        add_run(s, 2, NOW - timedelta(hours=3), epoch=f"{asked} without gpt", p_up=said)  # not every agent was asked
        shown = live.status(s, NOW, KEEP, RULES)["last_7_days"]["probability"]
        assert shown["claude"] == {"answers": 1, "given": 1, "distinct": 1}
        assert all(shown[a] == {"answers": 1, "given": 0, "distinct": 0} for a in ("gemini", "deepseek", "nvidia"))
        run = s.get(AnalysisRun, "run0")
        own = live._votes(run, live._outputs(s, ["run0"])["run0"], "BUY")
        add_quotes(s, NOW - timedelta(hours=1), 330)
        d = live._decision(s, run, own)
        row = json.loads(json.dumps(live._kept(run, own, d)))
        again = live._again(row, {row["rules"]: live.run_version(run)}, {})
    assert again is not None and {a: v.p_up for a, v in again.votes.items()} == {
        "claude": 0.62, "gpt": 0.5, "gemini": None, "deepseek": None, "nvidia": None, "fusion": None}  # fmt: skip


def test_the_audit_log_names_a_session_without_its_results(db: Database, decided: None) -> None:
    with db.session() as s:
        prepared(s)
        live.update(s, "op", FROM + 2 * DAY + timedelta(hours=9), RULES)
        entries = [e.details for e in s.scalars(select(ConfigAuditEvent).where(ConfigAuditEvent.target_type == live.KIND))]
    assert len(entries) == 3 and "exits" not in json.dumps(entries)
    assert all(set(d) == {"path", "op"} for e in entries for d in e["diff"]) and all(e["sha256"] for e in entries)


def test_a_recorded_decision_gives_the_same_figures_as_the_quotes(db: Database, decided: None) -> None:
    """The report must not depend on what is still in the quote history."""
    with db.session() as s:
        prepared(s)
        run = s.get(AnalysisRun, "run1")
        own = live._votes(run, live._outputs(s, ["run1"])["run1"], "BUY")
        direct = live._decision(s, run, own)
        assert direct is not None
        row = json.loads(json.dumps(live._kept(run, own, direct)))
        again = live._again(row, {row["rules"]: live.run_version(run)}, {})
    assert again is not None and (again.t0, again.hour, again.session, again.trend) == (direct.t0, direct.hour, direct.session, 1)
    a, b = sc.Market([direct]), sc.Market([again])
    for side in (1, -1):
        for h in sc.HORIZONS:
            assert a.outcome(direct, side, h) == pytest.approx(b.outcome(again, side, h), abs=1e-4)
    assert {k: sc.plan_result(direct, k) for k in sc.AGENTS} == dict(again.planned or {})


def test_a_session_is_never_read_twice_and_a_failure_loses_only_its_own(
    db: Database, decided: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, late = live._decision, FROM + 2 * DAY + timedelta(hours=9)
    with db.session() as s:
        prepared(s)
    monkeypatch.setattr(live, "_decision", lambda s, run, v: 1 / 0 if run.id == "run5" else real(s, run, v))
    with db.session() as s:
        broken = live.update(s, "op", late, RULES)
    assert broken["failed"] == [{"session": "2027-01-06", "error": "ZeroDivisionError"}] and "2027-01-06" not in [r["session"] for r in broken["recorded"]]
    read: list[str] = []
    monkeypatch.setattr(live, "_decision", lambda s, run, v: read.append(run.id) or real(s, run, v))
    with db.session() as s:
        assert [r["session"] for r in live.update(s, "op", late, RULES)["recorded"]] == ["2027-01-06"] and read == ["run5"]
        monkeypatch.setattr(live, "_decision", lambda *a: pytest.fail("a quote was read"))
        assert live.as_text(live.report(s, RULES)) == live.as_text(live.report(s, RULES))


@pytest.mark.parametrize("part", ["PROTOCOL", "SCOPE", "OD07_DECISION"])
def test_changed_rules_stop_the_measurement(db: Database, decided: None, monkeypatch: pytest.MonkeyPatch, part: str) -> None:
    with db.session() as s:
        prepared(s)
        if part == "PROTOCOL":
            monkeypatch.setattr(sc, "PROTOCOL", {**sc.PROTOCOL, "subjects": ["x"]})
        else:
            monkeypatch.setattr(live, part, {**live.SCOPE, "end": "never"} if part == "SCOPE" else "another decision")
        assert live.status(s, NOW, KEEP)["protocol_unchanged"] is False
        for call in (lambda: live.update(s, "op", NOW + 9 * DAY, None), lambda: live.report(s, None)):
            with pytest.raises(live.ScorecardClosed, match="changed after the registration"):
                call()


def test_a_session_whose_quotes_are_gone_is_named(db: Database, decided: None) -> None:
    with db.session() as s:
        add_run(s, 0, NOW - timedelta(hours=1))
        live.register(s, "op", NOW, KEEP, RULES)
        add_run(s, 1, FROM + timedelta(hours=10))
        add_quotes(s, FROM + 3 * DAY, 5)
        shown = live.status(s, FROM + 4 * DAY, KEEP)
        assert shown["waiting_beyond_the_quote_history"] == shown["sessions_waiting"] == ["2027-01-05"]
        live.update(s, "op", FROM + 4 * DAY, RULES)
        report = live.report(s, RULES)
        assert report["sessions_with_pruned_quotes"] == ["2027-01-05"] and report["runs_without_result"] == 1


def test_runs_that_leave_the_measurement_are_named(db: Database, decided: None) -> None:
    with db.session() as s:
        add_run(s, 1, NOW, failed=("gpt",))
        add_run(s, 2, NOW, timeframe="M5")
        add_run(s, 3, NOW, completed=False)
        shown = live.status(s, NOW + DAY, KEEP, RULES)["last_7_days"]
        assert shown["decisions"] == 1 and shown["runs_left_out"] == {"timeframe M5": 1, "not finished": 1}
        assert shown["versions_seen"]["gpt"] == [] and shown["votes"]["gpt"] == {"invalid": 1}


def test_the_versions_name_what_changed_against_the_one_in_force(db: Database) -> None:
    at = NOW
    with db.session() as s:
        runs = [s.get(AnalysisRun, add_run(s, k, at + timedelta(hours=k), models={"gpt": m}, fields=f))
                for k, (m, f) in enumerate([("a", ()), ("b", ()), ("a", ()), ("a", ("events",))])]  # fmt: skip
        out = live._outputs(s, [r.id for r in runs])
        seen = live._versions_seen((r.started_at.isoformat(), live._versions_of(r, out[r.id])) for r in runs)["gpt"]
    assert [(v["changed"], v["answers"], v["came_back"]) for v in seen] == [
        ([], 2, 1), (["model"], 1, 0), (["snapshot_fields"], 1, 0)]  # fmt: skip


def test_every_recorded_field_makes_a_version_and_a_failure_does_not(db: Database) -> None:
    at = NOW + timedelta(hours=1)
    with db.session() as s:

        def seen(i: int, **change: Any) -> tuple[str, str]:
            run = s.get(AnalysisRun, add_run(s, i, at, **change))
            found = live._votes(run, live._outputs(s, [run.id])[run.id], "BUY")
            assert found["fusion"].status == "ok"
            return found["gpt"].version, found["fusion"].version

        gpt, fused = seen(1)
        assert len(gpt) == 12 and seen(2) == (gpt, fused) and seen(3, failed=("gpt",)) == ("", fused)
        agent = [seen(4, models={"gpt": "m2"}), seen(5, snap={"prompt_sha256": {"gpt": "p2"}}),
                 seen(6, snap={"output_schema_sha256": "s2"}), seen(7, epoch="e/2"), seen(8, fields=("events",)),
                 seen(9, snap={"request_format_by_agent": {"gpt": "compact"}})]  # fmt: skip
        assert len({gpt, *(a for a, _ in agent)}) == 7 and {f for _, f in agent} == {fused}
        rules = [seen(10, config={"fusion_config_sha256": "f2"}), seen(11, config={"decision_epoch": "six"}),
                 seen(12, patch={"voting": {}}), seen(13, config={"fusion_extra_agents": ["nvidia"]})]  # fmt: skip
        assert len({fused, *(f for _, f in rules)}) == 5 and {a for a, _ in rules} == {gpt}


def test_the_unit_is_computed_from_the_bars_whatever_the_agents_are_shown(db: Database, decided: None) -> None:
    with db.session() as s:
        at = NOW + timedelta(hours=3)
        add_quotes(s, at - timedelta(minutes=5), 300, step=0.0)
        shown = {"levels": {"atr14": 400.0}}  # the same bars; the number was changed to pips
        run = s.get(AnalysisRun, add_run(s, 1, at, body=shown))
        found = live._decision(s, run, {})
        assert found is not None and found.atr == pytest.approx(4.0)
        assert live._shown_atr_differs([run]) == 1 and live._unreadable([run], RULES)["no_usable_bars"] == 0
        plain = s.get(AnalysisRun, add_run(s, 2, at, closes=[100.0 + 3 * (k % 2) for k in range(15)]))
        body = plain.provenance["decision_snapshot"]["body"]
        assert live._atr(plain) == pytest.approx(5.0) == pytest.approx(stops.atr(body["rates"]))  # with the gaps
        cents = [{**b, **{k: b[k] * 100 for k in ("high", "low", "close")}} for b in body["rates"]]
        assert one_decision(s, 3, at, body={"rates": cents}) is None  # bars in another unit than the quotes


def test_only_quarter_hour_bars_in_order_are_a_unit(db: Database) -> None:
    at = NOW + timedelta(hours=3)
    good = bars_before(at, [100.0] * 15)
    night = [{**b, "time": (datetime.fromisoformat(b["time"]) - timedelta(hours=1)).isoformat()} for b in good[:7]] + good[7:]

    def usable(rates: Any) -> bool:
        body = {"rates": rates}
        return live._bars(AnalysisRun(provenance={"decision_snapshot": {"body": body}})) is not None

    assert usable(good) and usable(night) and usable([*bars_before(at - timedelta(hours=9), [1.0] * 3), *good])
    for bad in (good[1:], good[::-1], bars_before(at, [100.0] * 15, 5), bars_before(at, [100.0] * 15, 60), None,
                [*good[:-1], {**good[-1], "high": None}], [*good[:-1], {**good[-1], "low": 200.0}],
                [*good[:-1], {**good[-1], "time": "now"}], [*good[:-1], good[-2]]):  # fmt: skip
        assert not usable(bad)


def one_decision(s: Any, i: int, at: datetime, **change: Any) -> sc.Decision | None:
    run = s.get(AnalysisRun, add_run(s, i, at, **change))
    return live._decision(s, run, {})


def test_the_entry_waits_for_the_answers_and_not_longer_than_a_minute(db: Database, decided: None) -> None:
    with db.session() as s:
        at = NOW + timedelta(hours=3)
        add_quotes(s, at - timedelta(minutes=5), 300, step=0.0)
        found = one_decision(s, 1, at)
        assert found is not None and found.t0 == at + timedelta(seconds=30) and found.trend == 1
        assert found.bars[0].time == at + timedelta(minutes=1) and found.bars[0].close == 100.0  # the bid
        down = one_decision(s, 2, at, closes=[100.0] * 10 + [104.0 - k for k in range(5)])
        assert down is not None and down.trend == -1
        late = NOW + timedelta(days=2)
        add_quotes(s, late + timedelta(minutes=2), 5)
        assert one_decision(s, 3, late) is None


def test_only_new_quotes_of_the_same_known_broker_are_read(db: Database, decided: None) -> None:
    with db.session() as s:
        at = NOW + timedelta(days=3)
        done = at + timedelta(seconds=30)
        ask = {"instrument": "XAUUSD", "data_origin": "live"}
        good = {"source": "mt5-gateway", "broker_server": "Demo"}
        for price, quoted, observed, more in (
            (101.0, done - timedelta(seconds=20), done + timedelta(seconds=1), good),  # an old price seen later
            (102.0, done + timedelta(seconds=1), done - timedelta(seconds=1), good),  # seen before the answers
            (103.0, done, done, {**good, "broker_server": "Other"}), (104.0, done, done, {**good, "broker_server": None}),
            (105.0, done, done, {**good, "source": "elsewhere"}),
            (106.0, done + timedelta(seconds=5), done + timedelta(seconds=5), good)):  # fmt: skip
            s.add(MarketSnapshot(bid=price, ask=price + 0.2, quote_time=quoted, observed_at=observed, **ask, **more))
        s.flush()
        found = one_decision(s, 1, at)
        assert found is not None and found.bid == 106.0
        assert one_decision(s, 2, at, server=None) is None


def test_a_plan_is_converted_from_pips_with_the_recorded_pip(db: Database, decided: None) -> None:
    with db.session() as s:
        run = s.get(AnalysisRun, add_run(s, 1, NOW))
        vote = live._votes(run, live._outputs(s, [run.id])[run.id], None)["claude"]
        assert (vote.stop, vote.target, vote.ttl_minutes) == (3.0, 6.0, 60.0) and vote.payload is not None


def test_the_host_commands_are_blocked_without_a_decision(db: Database, monkeypatch: pytest.MonkeyPatch,
                                                         tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setattr(live, "OD07_DECISION", None)
    monkeypatch.setenv("MAQ_HOME", str(tmp_path))
    monkeypatch.setenv("MAQ_API_DATABASE_URL", str(db.url))
    assert cli.main(["a7", "scorecard-register", "--operator", "op"]) == 3
    assert cli.main(["a7", "scorecard-update", "--operator", "op"]) == 3 == cli.main(["a7", "scorecard-report"])
    assert "Nothing was read" in capsys.readouterr().err
    assert cli.main(["a7", "scorecard-update"]) == 2
    assert cli.main(["a7", "scorecard-status"]) == 0
    assert json.loads(capsys.readouterr().out)["registered"] is False


def test_lost_fusion_files_are_refused_before_anything_is_recorded(db: Database, decided: None, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setenv("MAQ_HOME", str(tmp_path))
    monkeypatch.setenv("MAQ_API_DATABASE_URL", str(db.url))
    monkeypatch.setattr(live, "update", lambda *a: pytest.fail("a session was read"))
    assert cli.main(["a7", "scorecard-update", "--operator", "op"]) == 2
    assert "cannot be read" in capsys.readouterr().err
    assert cli.main(["a7", "scorecard-status"]) == 0


def test_the_replay_follows_the_recorded_rules_and_knows_what_it_lacks(tmp_path: Path) -> None:
    import argparse
    import hashlib

    import yaml

    from maq_api.services.ai_profiles import merged_fusion
    from maq_api.services.analysis import FIVE_AGENT_EPOCH, legacy, with_extra_agents

    shipped = (Path(cli.__file__).parents[4] / "config" / "fusion_config.yaml").read_bytes()
    now, before = tmp_path / "now.yaml", tmp_path / "before.yaml"
    now.write_bytes(shipped)
    before.write_bytes(shipped + b"\n# earlier\n")
    sha = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (now, before)}
    five = {p: hashlib.sha256(f"{v}+nvidia+{FIVE_AGENT_EPOCH}".encode()).hexdigest() for p, v in sha.items()}

    def answers(n: int) -> list[dict[str, Any]]:
        return [{"model": a, "action": "BUY", "confidence": 0.9, "context": {"regime": "trending_up"}} for a in sc.AGENTS[:n]]

    one = cli._scorecard_replay(argparse.Namespace(fusion_config=now))
    both = cli._scorecard_replay(argparse.Namespace(fusion_config=tmp_path))
    old = {"fusion_config_sha256": five[before], "extra_agents": ["nvidia"]}
    assert one(old) is None and both(old)(answers(5)) == "BUY" and both(old)(answers(1)) == "HOLD"
    assert one({"fusion_config_sha256": sha[now], "extra_agents": []})(answers(4)) == "BUY"
    assert one({"fusion_config_sha256": sha[now], "extra_agents": ["nvidia"]}) is None  # not the sha of such a run
    assert one({})(answers(5)) == "BUY"
    # five answers, three agreeing on the regime: allowed only by the rule for five agents, and not under a stricter profile
    mixed = [{**a, "context": {"regime": "trending_up" if k < 3 else "ranging"}} for k, a in enumerate(answers(5))]
    with_five = {"fusion_config_sha256": five[now], "extra_agents": ["nvidia"], "decision_epoch": FIVE_AGENT_EPOCH}
    file = yaml.safe_load(shipped)
    engine = legacy("fusion.fusion_engine", str(Path(cli.__file__).parents[4]))
    for patch, action in ((None, "BUY"), ({"regime_agreement": {"min_agreement_ratio": 0.9}}, "HOLD")):
        rules = {**with_five, "fusion_patch": patch}
        as_live = with_extra_agents(merged_fusion(file, patch) if patch else file, ["nvidia"])  # analysis._fuse_and_check
        assert one(rules)(mixed) == action == engine.decision_signal(engine.fuse_signals(mixed, as_live))["action"]
    later = hashlib.sha256(f"{sha[now]}+nvidia+five/2".encode()).hexdigest()  # the epoch of the run, not of this build
    assert one({"fusion_config_sha256": later, "extra_agents": ["nvidia"], "decision_epoch": "five/2"}) is not None
    six = hashlib.sha256(f"{sha[now]}+nvidia,grok+{FIVE_AGENT_EPOCH}".encode()).hexdigest()
    assert one({"fusion_config_sha256": six, "extra_agents": ["nvidia", "grok"]}) is None  # a voter nobody measures
    strict = {"fusion_config_sha256": sha[now], "extra_agents": [], "fusion_patch": {"quorum": {"min_agreeing_agents": 4}}}
    assert one(strict)(answers(3)) == "HOLD" and one({**strict, "fusion_patch": None})(answers(3)) == "BUY"
    with pytest.raises(OSError, match="no fusion configuration"):
        (tmp_path / "empty").mkdir()
        cli._scorecard_replay(argparse.Namespace(fusion_config=tmp_path / "empty"))


def test_only_the_host_command_imports_the_scorecard() -> None:
    source = Path(cli.__file__).parent
    users = set()
    for path in source.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom | ast.Import) for a in n.names}
        modules = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        if any(x.split(".")[-1] in ("scorecard", "scorecard_live") for x in names | modules):
            users.add(path.relative_to(source).as_posix())
    # comex_* and flow_filter are LAB and imported by no module of the system (test_comex, test_flow_filter)
    assert users == {"cli.py", "intelligence/comex_replay.py", "intelligence/comex_value.py", "intelligence/flow_filter.py",
                     "intelligence/scorecard_display.py", "intelligence/scorecard_live.py"}  # fmt: skip


def test_correlation_equals_the_standard_library() -> None:
    a, b = [1.0, 2.0, 4.0, 3.0], [2.0, 1.0, 5.0, 4.0]
    assert sc.correlation(a, b) == round(statistics.correlation(a, b), 4)
    assert sc.correlation([1.0, 1.0, 1.0], b[:3]) is None and math.isclose(sc._ranks([5, 1, 5])[0], 2.5)


# --------------------------------------------------------------------------- the dashboard display (operator 2026-12-27)
DISPLAYED = FROM + 2 * DAY + timedelta(hours=9)
NO_RUN: dict[str, Any] = {"recorded": [], "failed": []}


def displayed(s: Any, run: dict[str, Any] = NO_RUN, kept: dict[str, Any] | None = None, now: datetime = DISPLAYED) -> dict[str, Any]:
    return json.loads(json.dumps(display.build(s, now, KEEP, RULES, run, kept), default=str))


def test_the_addition_changes_nothing_that_was_registered() -> None:
    """The stored scope is compared word for word on every read: an edit here would close the running measurement."""
    assert sc.protocol_sha256() == "621034c36f4491315a74ef4ca25c19256b49d74bb844832225e5fc0037de2cc4"
    assert live.SCOPE["isolation"][0] == "host command only; no route, no scheduler, no dashboard"
    assert "operator 2026-12-27" in display.DISPLAY_DECISION


def filled(s: Any, monkeypatch: pytest.MonkeyPatch, sessions: int = 3) -> datetime:
    """Sessions of 40 analyses with made-up exits: calls, probabilities and calibration cells are really there. Returns a time after them."""
    price = random.Random(5)

    def decision(_s: Any, run: Any, votes: Any) -> sc.Decision:
        moves = {h: 100.0 + price.gauss(0, 3) for h in sc.HORIZONS}
        t0 = run.completed_at.replace(tzinfo=UTC) + timedelta(seconds=5)
        return sc.Decision(run.id, t0, 100.0, 100.2, 4.0, votes, {h: (m, m + 0.2) for h, m in moves.items()}, 1, [], rules=live.run_version(run))

    monkeypatch.setattr(live, "_decision", decision)
    add_run(s, 0, NOW - timedelta(hours=1))
    live.register(s, "op", NOW, KEEP, RULES)
    for n in range(sessions):
        for k in range(40):
            p_up = {a: round(price.random(), 2) for a in sc.AGENTS} | {"nvidia": 0.5}
            actions = {a: price.choice(["BUY", "SELL", "HOLD"]) for a in sc.AGENTS} | {"nvidia": "BUY" if (n, k) == (sessions - 1, 39) else "HOLD"}
            add_run(s, 1 + 40 * n + k, FROM + n * DAY + timedelta(minutes=30 * k + 5), actions=actions, p_up=p_up)
    return FROM + sessions * DAY + timedelta(hours=9)


def same(shown: Any, source: Any) -> None:
    """Every number shown is the report's own; what is left out is only left out."""
    if isinstance(shown, dict):
        for k, v in shown.items():
            same(v, source[k])
    elif isinstance(shown, list) and shown and isinstance(shown[0], dict):
        assert len(shown) == len(source)
        for a, b in zip(shown, source, strict=True):
            same(a, b)
    else:
        assert shown == source


def test_every_figure_is_the_one_of_the_host_report(db: Database, decided: None, monkeypatch: pytest.MonkeyPatch) -> None:
    with db.session() as s:
        now = filled(s, monkeypatch)
        run = live.update(s, "op", now, RULES)
        shown, full = displayed(s, run, now=now), json.loads(live.as_text(live.report(s, RULES)))
    assert shown["run"]["recorded"] == full["sessions_recorded"] == shown["report"]["sessions_recorded"] and len(full["sessions_recorded"]) == 3
    assert shown["min_sessions"] == 20 and set(shown["report"]["subjects"]) == set(sc.SUBJECTS)
    for name, block in shown["report"]["subjects"].items():
        source = full["subjects"][name]
        same(block["calls"], source)
        same(block["direction_60"], source["direction"]["60"])
        same(block["skill"], source.get("skill"))
        same(block["versions"], source["versions"]["each"])
    same(shown["report"]["views"], full["views"])
    gpt = shown["report"]["subjects"]["gpt"]
    assert gpt["skill"]["brier"] > 0 and gpt["direction_60"]["hit_rate"]["estimate"] > 0 and shown["report"]["views"]["day"]


def test_no_price_no_single_decision_and_no_snapshot_leave_the_command(
    db: Database, decided: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.session() as s:
        now = filled(s, monkeypatch)
        shown = displayed(s, live.update(s, "op", now, RULES), now=now)
    text = json.dumps(shown)
    for word in ('"bid"', '"ask"', '"exits"', '"t0"', '"snapshot_fields":', '"run1"', '"payload"', '"rates"', '"spread"'):
        assert word not in text
    nvidia = shown["report"]["subjects"]["nvidia"]  # one single call in the whole measurement
    assert nvidia["direction_60"]["votes"] == 1 and "hit_rate" not in nvidia["direction_60"] and "edge_net_atr" not in nvidia["calls"]
    cells = [x for rows in shown["report"]["views"].values() for row in rows for x in row["subjects"].values()]
    assert any(x["calls"] < display.MIN_CELL for x in cells) and all("hit_rate" not in x for x in cells if x["calls"] < display.MIN_CELL)
    bins = [c for b in shown["report"]["subjects"].values() if b["skill"] for c in b["skill"]["calibration"]]
    assert all(("rose" in c) == (c["answers"] >= display.MIN_CELL) for c in bins) and {"rose" in c for c in bins} == {True, False}


def test_an_interval_needs_the_sessions_of_the_method() -> None:
    row = {"votes": 50, "hit_rate": {"available": True, "estimate": 1.0, "ci_low": 1.0, "ci_high": 1.0, "sessions": 1}}
    assert display._shown(row, ("votes", "hit_rate"), "votes", ("votes",))["hit_rate"] == {"available": True, "estimate": 1.0, "sessions": 1}
    row["hit_rate"]["sessions"] = 20  # type: ignore[index]
    assert "ci_low" in display._shown(row, ("votes", "hit_rate"), "votes", ("votes",))["hit_rate"]


def test_a_session_that_another_start_recorded_is_not_missing(db: Database, decided: None) -> None:
    with db.session() as s:
        prepared(s)
        first = live.update(s, "op", DISPLAYED, RULES)["recorded"][0]["session"]
        failed = [{"session": first, "error": "VersionError"}, {"session": "2027-02-01", "error": "DataError"}]
        assert display.still_missing(s, {"recorded": [], "failed": failed})["failed"] == failed[1:]


def test_the_report_is_made_again_only_for_another_session(db: Database, decided: None, monkeypatch: pytest.MonkeyPatch) -> None:
    with db.session() as s:
        prepared(s)
        first = displayed(s, live.update(s, "op", DISPLAYED, RULES))
        monkeypatch.setattr(live, "report", lambda *a: pytest.fail("made again"))
        again = displayed(s, kept=first, now=DISPLAYED + timedelta(hours=1))
        assert again["report"] == first["report"] and again["written_at"] != first["written_at"]
        monkeypatch.setenv("MAQ_BUILD_COMMIT", "another")  # a corrected release never shows the earlier release's figures
        with pytest.raises(pytest.fail.Exception, match="made again"):
            displayed(s, kept=first)
        monkeypatch.delenv("MAQ_BUILD_COMMIT")
        for other in ({**first, "report_key": [0]}, {**first, "schema": "x"}, None):
            with pytest.raises(pytest.fail.Exception, match="made again"):
                displayed(s, kept=other)


def test_before_the_first_session_nothing_is_invented(db: Database, decided: None) -> None:
    with db.session() as s:
        assert displayed(s)["report"] is None  # not registered
        prepared(s)
        shown = displayed(s, now=FROM + timedelta(hours=1))
    assert shown["report"]["sessions_recorded"] == [] and shown["report"]["decisions"] == 0
    skill = shown["report"]["subjects"]["gpt"]["skill"]
    assert skill["verdict"] == "too_few_sessions" and "brier" not in skill and shown["report"]["subjects"]["gpt"]["direction_60"] == {"votes": 0}


def test_the_command_writes_the_file_after_the_records_and_says_when_it_is_closed(
    db: Database, decided: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "scorecard-display.json"
    monkeypatch.setenv("MAQ_API_DATABASE_URL", str(db.url))
    monkeypatch.setattr(cli, "_scorecard_replay", lambda args: RULES)
    with db.session() as s:
        prepared(s)
        s.commit()
    real = datetime

    class Later(real):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
            return DISPLAYED

    monkeypatch.setattr("datetime.datetime", Later)
    assert cli.main(["a7", "scorecard-update", "--operator", "op", "--display", str(out)]) == 0
    found = json.loads(out.read_text())
    assert found["run"]["recorded"] and found["status"]["sessions_waiting"] == [] and [p.name for p in tmp_path.glob(".scorecard-*")] == []
    monkeypatch.setattr(live, "SCOPE", {**live.SCOPE, "end": "never"})
    assert cli.main(["a7", "scorecard-update", "--operator", "op", "--display", str(out)]) == 3
    closed = json.loads(out.read_text())
    assert closed["report"] is None and closed["status"]["protocol_unchanged"] is False and closed["run"]["failed"][0]["error"] == "ScorecardClosed"


def test_the_view_says_missing_damaged_foreign_and_old(tmp_path: Path) -> None:
    now = datetime(2027, 1, 7, 12, tzinfo=UTC)
    path = tmp_path / "scorecard-display.json"
    assert scorecard_view.view(None, now)["reason"] == scorecard_view.view(path, now)["reason"] == "not_written"
    good = {"schema": display.SCHEMA, "authorization": "a", "written_at": (now - timedelta(hours=2)).isoformat(), "min_sessions": 20,
            "run": {}, "status": {}, "report": None, "report_key": None}  # fmt: skip
    for bad in ("", "[]", "{", json.dumps({**good, "schema": "x"}), json.dumps({**good, "written_at": "soon"}), json.dumps({"schema": display.SCHEMA})):
        path.write_text(bad)
        found = scorecard_view.view(path, now)
        assert (found["available"], found["reason"], found["report"]) == (False, "unreadable", None)
    path.write_text(json.dumps(good))
    found = scorecard_view.view(path, now)
    assert found["available"] and not found["overdue"] and "report_key" not in found
    assert scorecard_view.view(path, now + timedelta(hours=1))["overdue"]
    (link := tmp_path / "link.json").symlink_to(path)
    assert scorecard_view.view(link, now)["reason"] == "unreadable"


def test_the_api_reads_the_file_and_never_the_measurement() -> None:
    tree = ast.parse((Path(cli.__file__).parent / "services/scorecard_view.py").read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "maq_api" not in names and "sqlalchemy" not in names
