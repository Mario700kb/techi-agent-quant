"""A7 decision scorecard: the measurement on synthetic decisions, and the closed door to live data."""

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
from sqlalchemy import event

from maq_api import cli
from maq_api.db.models import (
    AgentOutput,
    AnalysisRequest,
    AnalysisRun,
    FusionDecision,
    MarketSnapshot,
    Operator,
)
from maq_api.db.session import Database
from maq_api.intelligence import counterfactual as cf
from maq_api.intelligence import scorecard as sc
from maq_api.intelligence import scorecard_live as live
from maq_api.services import stops
from maq_api.services.config_versions import VersionError

T0 = datetime(2025, 11, 3, 10, tzinfo=UTC)  # synthetic; no clock change in the following 100 days
PINNED = "099303bb04653d30612194a3e14e81065c0ac7c1ff2df8f7560792c7b4fef067"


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
    start, end = live.START, live.END
    assert end - start == timedelta(weeks=sc.PROTOCOL["period"]["weeks"]) and start.weekday() == 0
    assert end + live.TAIL <= live.LOOK_FROM


# --------------------------------------------------------------------------- direction
def test_costs_are_paid_on_the_side_that_pays_them() -> None:
    d = decision(0, 2.0, spread=0.2, exit_spread=0.6)
    market = sc.Market([d])
    buy, sell = market.row(d, 1, 60), market.row(d, -1, 60)
    assert buy is not None and sell is not None
    assert buy.gross == pytest.approx(0.5) and sell.gross == pytest.approx(-0.5)
    assert buy.cost == pytest.approx((0.2 + 0.1) / 4) and sell.cost == pytest.approx((0.6 + 0.1) / 4)


def test_a_sell_in_a_rising_market_is_compared_with_the_rise() -> None:
    """Every other session rose 0.5 ATR. A SELL before a fall of 0.25 ATR beat that drift by 0.75 before its cost."""
    rows = [decision(i, -1.0 if i == 0 else 2.0) for i in range(30)]
    row = sc.Market(rows).row(rows[0], -1, 60)
    assert row is not None and row.control == pytest.approx(-0.5)
    assert row.edge_gross == pytest.approx(0.75) and row.edge_net == pytest.approx(0.75 - 0.3 / 4)


def test_the_hour_is_london_time_and_the_session_the_brokers() -> None:
    summer, winter = datetime(2025, 7, 1, 23, 30, tzinfo=UTC), datetime(2025, 12, 1, 23, 30, tzinfo=UTC)
    made = [sc.Decision("x", t, 100.0, 100.2, 4.0, {}, {}) for t in (summer, winter)]
    assert [d.hour for d in made] == [0, 23]  # British summer time
    assert [d.session for d in made] == ["2025-07-02", "2025-12-02"]  # 17:00 New York starts the next session


def test_the_control_takes_the_drift_away_and_never_uses_the_own_session() -> None:
    rising = [decision(i, 2.0 if i else 50.0, claude="BUY") for i in range(30)]
    market = sc.Market(rising)
    first, other = market.row(rising[0], 1, 60), market.row(rising[1], 1, 60)
    assert first is not None and other is not None
    assert first.control == pytest.approx(0.5)  # the 29 others only, not its own 12.5
    assert other.control == pytest.approx((28 * 0.5 + 12.5) / 29)
    always = sc.direction(market.rows(lambda d: 1, 60), "x", 200)
    assert always["gross_atr"] > 0.5 and always["edge_gross_atr"]["estimate"] == pytest.approx(0.0, abs=1e-6)


def test_the_control_falls_back_to_every_hour_when_the_hour_is_thin() -> None:
    many = [decision(i, 1.0) for i in range(30)]
    late = [decision(100 + k, 9.0, session=k, hour=5) for k in range(2)]
    market = sc.Market([*many, *late])
    assert market.control(late[0], 60) == pytest.approx((29 * 0.25 + 2.25) / 30)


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
    report = sc.evaluate(study(1, 0.5), resamples=400)
    found = {s: b["verdict"] for s, b in report["subjects"].items()}
    assert found["deepseek"] == "carries_information" and found["gemini"] == "does_not_pay"
    assert found["claude"] == found["gpt"] == found["nvidia"] == found["fusion"] == "not_enough_votes"
    assert report["subjects"]["claude"]["p_adjusted_positive"] == 1.0


def test_an_agent_that_knows_nothing_is_never_called_informed() -> None:
    for seed in range(12):
        rows = sc.Market(study(seed, 0.0)).rows(lambda d: sc._side(d, "deepseek"), 60)
        assert judge(rows, "deepseek")["verdict"] in ("inconclusive", "does_not_pay")


def test_the_correction_counts_all_six_subjects_even_the_silent_ones() -> None:
    out = judge(sc.Market(study(1, 0.5)).rows(lambda d: sc._side(d, "deepseek"), 60), "deepseek")
    assert out["p_adjusted_positive"] == pytest.approx(6 / 401, abs=1e-5)


def judge(rows: list[sc.Row], subject: str = "gpt") -> dict[str, Any]:
    days = sorted(date.fromisoformat(r.decision.session) for r in rows)
    return sc.verdicts({subject: rows}, 400, (days[0], days[-1] + timedelta(days=1)))[subject]


def rows_with(gross: float, control: float, cost: float, sessions: int = 64, per: int = 10) -> list[sc.Row]:
    r = random.Random(5)
    return [sc.Row(decision(1000 * k + j, 0.0, session=k), 1, gross + r.gauss(0, 0.05), control, cost)
            for k in range(sessions) for j in range(per)]  # fmt: skip


def test_the_verdict_is_about_the_advantage_after_control_and_costs() -> None:
    def verdict(rows: list[sc.Row]) -> str:
        return str(judge(rows)["verdict"])

    assert verdict(rows_with(0.3, 0.0, 0.1)) == "carries_information"
    assert verdict(rows_with(0.3, 0.0, 0.4)) == "does_not_pay"  # right on average, not after its costs
    assert verdict(rows_with(0.3, 0.3, 0.1)) == "does_not_pay"  # only the drift of that hour
    assert verdict(rows_with(0.1, 0.0, 0.1)) == "inconclusive"
    assert verdict(rows_with(0.3, 0.0, 0.1, sessions=39)) == "not_enough_votes"
    assert verdict(rows_with(0.3, 0.0, 0.1, per=3)) == "not_enough_votes"


def test_votes_that_miss_a_third_of_the_period_are_not_tested() -> None:
    """Silencing an agent because it was winning (or losing) would turn luck into a verdict."""
    rows = rows_with(0.3, 0.0, 0.1, sessions=63)
    whole = sorted({r.decision.session for r in rows})
    period = (date.fromisoformat(whole[0]), date.fromisoformat(whole[-1]) + timedelta(days=1))

    def cut(last_third: int) -> dict[str, Any]:
        kept = [r for r in rows if r.decision.session < whole[42]]
        kept += [r for r in rows if r.decision.session >= whole[42]][:last_third]
        return sc.verdicts({"gpt": kept}, 400, period)["gpt"]

    assert cut(210)["verdict"] == "carries_information" and cut(210)["votes_by_third"] == [0.3333, 0.3333, 0.3333]
    assert cut(74)["votes_by_third"][2] < 0.15 and cut(74)["verdict"] == "votes_not_spread"
    assert cut(75)["votes_by_third"][2] >= 0.15 and cut(75)["verdict"] == "carries_information"
    assert cut(0)["p_adjusted_positive"] == 1.0


def test_a_schedule_that_stopped_does_not_shrink_the_period() -> None:
    """45 good sessions and then nothing at all: the days without a run count as days of the period."""
    rows = [decision(100 * i + j, 4.0, session=i, hour=j, gpt="BUY", claude="SELL") for i in range(45) for j in range(5)]
    rows += [decision(9000 + i, -4.0, session=i, hour=9) for i in range(45)]  # another hour: a control that moves
    own = sc.evaluate(rows, resamples=100)["subjects"]["gpt"]
    start = date.fromisoformat(rows[0].session)
    full = sc.evaluate(rows, resamples=100, period=(start, start + timedelta(days=68)))["subjects"]["gpt"]
    assert own["votes_by_third"] == [0.3333] * 3 and own["verdict"] != "votes_not_spread"
    assert full["votes_by_third"][2] == 0.0 and full["verdict"] == "votes_not_spread"
    assert sc._shares([], (start, start)) == [0.0] * 3  # and a vote outside the period stays in its first or last third
    edge = sc.Market(rows).rows(lambda d: sc._side(d, "gpt"), 60)
    assert sum(sc._shares(edge, (start + timedelta(days=5), start + timedelta(days=9)))) == pytest.approx(1, abs=1e-3)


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
    assert block["gpt"]["direction"]["60"]["votes"] == 256  # nothing is left out
    assert (found["count"], found["latest"], found["latest_share_of_votes"]) == (3, "last", round(16 / 256, 4))
    old, new, last = found["each"]
    assert [v["version"] for v in found["each"]] == ["old", "new", "last"] and (old["votes"], old["sessions"]) == (120, 30)
    assert old["hit_rate"]["estimate"] == 0.5 and new["hit_rate"]["estimate"] == 1.0
    assert last["votes"] == 16 and "hit_rate" not in last and "edge_net_atr" not in last  # too few to describe
    assert "p_le_zero" not in json.dumps(found)
    back = [*rows, *(decision(7000 + j, 4.0, session=64, hour=j, gpt=vote(0, "BUY")) for j in range(2))]
    again = sc.evaluate(back, resamples=20)["subjects"]["gpt"]["versions"]
    assert again["latest"] == "old" and again["count"] == 3  # the one in use at the end, not the last new one
    few = [decision(100 * i + j, 4.0, session=i, hour=j, gpt="BUY") for i in range(19) for j in range(6)]
    assert "hit_rate" not in sc.evaluate(few, resamples=20)["subjects"]["gpt"]["versions"]["each"][0]  # 114 calls, 19 days
    held = block["claude"]["versions"]
    assert [v["answers"] for v in held["each"]] == [120, 120, 16] and held["latest_share_of_votes"] is None


def test_both_directions_of_the_test_are_corrected() -> None:
    out = judge(rows_with(-0.3, 0.0, 0.1))
    assert out["p_adjusted_negative"] == pytest.approx(6 / 401, abs=1e-5) and out["p_adjusted_positive"] == 1.0


def test_secondary_figures_carry_no_p_value() -> None:
    report = sc.evaluate(study(2, 0.3), resamples=60)
    text = json.dumps({k: v for k, v in report.items() if k != "subjects"}) + json.dumps(
        [{k: v for k, v in b.items() if not k.startswith("p_adjusted")} for b in report["subjects"].values()])  # fmt: skip
    assert "p_le_zero" not in text and "p_adjusted" not in text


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
    out = sc.hold_quality(sc.Market(rows), "claude", 200)
    assert out["holds"] == 30 and out["difference_atr"]["ci_high"] < 0
    assert out["calls_of_others_not_joined"]["votes"] == 30
    assert out["calls_of_others_not_joined"]["edge_net_atr"]["estimate"] < 0


def test_a_plan_is_a_simulation_of_its_own_and_can_disagree_with_the_direction() -> None:
    """The price falls through the stop and ends the hour higher: right direction, losing plan."""
    bars = tuple(cf.Bar(T0 + timedelta(minutes=m), p, p, p, p) for m in range(60) for p in [98.0 if m < 5 else 103.0])
    vote = sc.Vote("ok", "BUY", 0.7, stop=1.0, target=5.0, ttl_minutes=60)
    d = sc.Decision("p", T0, 100.0, 100.2, 4.0, votes(gpt=vote), {15: None, 60: (103.0, 103.2), 240: None}, 0, bars)
    report = sc.evaluate([d], resamples=50)["subjects"]["gpt"]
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
    out = sc.fusion_contribution(sc.Market([d]), lambda _: veto, 50)["agents"]["gpt"]
    assert out["counts"] == {"only_without": 1} and out["edge_net_atr"]["only_without"]["estimate"] < 0
    own = {"claude": "SELL", "gemini": "SELL"}
    d = decision(0, -4.0, fusion="HOLD", gpt=sc.Vote("ok", "HOLD", payload={"action": "HOLD", "veto": True}),
                 **{k: sc.Vote("ok", a, payload={"action": a}) for k, a in own.items()})  # fmt: skip
    out = sc.fusion_contribution(sc.Market([d]), lambda _: veto, 50)["agents"]["gpt"]
    assert out["edge_net_atr"]["only_without"]["estimate"] == pytest.approx(1.0 - 0.3 / 4)


def test_a_turned_signal_is_its_own_group() -> None:
    def leader(signals: list[dict[str, Any]]) -> str:
        return str(signals[0]["action"])

    d = decision(0, 4.0, fusion="BUY", **{k: sc.Vote("ok", a, payload={"action": a})
                                          for k, a in {"claude": "BUY", "deepseek": "SELL"}.items()})  # fmt: skip
    out = sc.fusion_contribution(sc.Market([d]), lambda _: leader, 50)["agents"]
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
    assert shown["subjects"]["gpt"]["direction"]["60"]["votes"] == 1 and shown["data"]["source"] == "synthetic"
    protected = dataset(datetime(2026, 12, 1, tzinfo=UTC), "authorized_dev", authorization_ref="X")
    path.write_text(json.dumps(protected))
    assert cli.main(["a7", "scorecard", "--input", str(path)]) == 3
    assert cli.main(["a7", "scorecard-protocol"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["od07_decision"] is None and shown["protocol_sha256"] == sc.protocol_sha256()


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
            timeframe: str = "M15", completed: bool = True) -> str:  # fmt: skip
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
                          payload={"action": act, "ttl_minutes": 60}))  # fmt: skip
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
BEFORE = live.START - timedelta(days=1)


def test_the_live_side_is_closed_in_the_shipped_code(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    assert live.OD07_DECISION is None and cf.FORWARD_DATA_POLICY is None
    monkeypatch.setattr(live, "_decision", lambda *a: pytest.fail("a quote was read"))
    with db.session() as s:
        add_run(s, 1, live.START + timedelta(days=1))
        with pytest.raises(live.ScorecardClosed, match="OD-07 is open"):
            live.register(s, "op", BEFORE, KEEP, None)
        with pytest.raises(live.ScorecardClosed, match="OD-07 is open"):
            live.look(s, "op", live.LOOK_FROM, None)
        assert live.status(s, live.LOOK_FROM, KEEP)["votes"] is None


def test_the_registration_happens_once_before_the_start_and_fixes_no_version(db: Database, decided: None) -> None:
    def register(at: datetime = BEFORE, keep: int = KEEP) -> dict[str, Any]:
        return live.register(s, "op", at, keep, RULES)

    with db.session() as s:
        with pytest.raises(live.ScorecardClosed, match="keeps 3000000 rows"):
            register(keep=3_000_000)
        with pytest.raises(live.ScorecardClosed, match="no scheduled run"):
            register()
        add_run(s, 1, BEFORE - timedelta(hours=3), trigger="manual")
        with pytest.raises(live.ScorecardClosed, match="no scheduled run"):
            register()
        add_run(s, 2, BEFORE - timedelta(hours=2), failed=("nvidia",))  # an agent may be missing
        with pytest.raises(live.ScorecardClosed, match="has started"):
            register(live.START)
        done = register()
        assert done["checked_run"] == "run2" and "agents" not in done and "run" not in done
        with pytest.raises(live.ScorecardClosed, match="already registered"):
            register()
        with pytest.raises(VersionError, match="version"):  # a second writer that passed the check above
            live._write(s, "op", "register", {"other": 1})


@pytest.mark.parametrize(("change", "code"), [
    ({"body": {"stop_units": {}}}, "no_pip_size"), ({"body": {"rates": []}}, "no_usable_bars"), ({"server": None}, "no_broker_server"),
    ({"config": {"fusion_config_sha256": "lost"}}, "fusion_rules_not_replayable")])  # fmt: skip
def test_a_change_that_would_break_the_reading_is_refused_before_and_shown_during_the_period(
    db: Database, decided: None, change: dict[str, Any], code: str
) -> None:
    with db.session() as s:
        add_run(s, 0, BEFORE - timedelta(hours=2), **change)
        with pytest.raises(live.ScorecardClosed, match=code):
            live.register(s, "op", BEFORE, KEEP, RULES)
        add_run(s, 1, BEFORE - timedelta(hours=1))
        live.register(s, "op", BEFORE, KEEP, RULES)
        add_run(s, 2, live.START + timedelta(hours=1))
        add_run(s, 3, live.START + timedelta(hours=2), **change)
        shown = live.status(s, live.START + timedelta(days=1), KEEP, RULES)["unreadable_runs"]
        assert {k for k, n in shown.items() if n} == {code} and shown[code] == 1


def prepared(s: Any, *, quotes_from: datetime | None = None) -> None:
    add_run(s, 0, BEFORE - timedelta(hours=1))
    live.register(s, "op", BEFORE, KEEP, RULES)
    add_quotes(s, quotes_from or live.START - timedelta(minutes=5), 1)
    at = live.START + timedelta(hours=10)
    add_run(s, 1, at)
    add_run(s, 2, at + timedelta(minutes=20), models={"nvidia": "other"})
    add_run(s, 3, at + timedelta(minutes=40), trigger="manual")
    add_run(s, 4, at + timedelta(minutes=50), fields=("events",))
    add_run(s, 5, live.END + timedelta(hours=1))
    add_run(s, 6, at + timedelta(minutes=55), simulated=True)
    add_quotes(s, at, 330)
    add_run(s, 7, live.START + timedelta(days=9))  # no quote after it


def test_the_look_reads_once_and_counts_every_version(db: Database, decided: None) -> None:
    with db.session() as s:
        prepared(s)
        with pytest.raises(live.ScorecardClosed, match="opens at"):
            live.look(s, "op", live.LOOK_FROM - timedelta(seconds=1), None)
        blind = live.status(s, live.LOOK_FROM, KEEP, RULES)
        assert blind["decisions"] == 4 and all(v == {"BUY": 4} for v in blind["votes"].values()) and len(blind["votes"]) == 6
        assert blind["history_reaches_the_start"] and blind["protocol_unchanged"] and blind["retention_is_enough"]
        assert blind["context_seen"] == {"code_commit": {"c1": 4}, "risk_config_sha256": {"k": 4}}
        assert not any(blind["unreadable_runs"].values())
        assert blind["runs_left_out"] == {"trigger manual": 1, "simulated": 1} and blind["shown_atr_differs"] == 0
        nvidia = blind["versions_seen"]["nvidia"]
        assert [(v["answers"], v["came_back"], v["changed"]) for v in nvidia] == [
            (2, 1, []), (1, 0, ["model"]), (1, 0, ["model", "snapshot_fields"])]  # fmt: skip
        assert nvidia[0]["last"] == (live.START + timedelta(days=9)).isoformat() > nvidia[2]["last"]
        assert "bid" not in json.dumps(blind) and "edge" not in json.dumps(blind)
        report = live.look(s, "op", live.LOOK_FROM, RULES)
    assert report["scheduled_runs"] == 4 and report["runs_without_entry_quote_or_atr"] == 1
    assert report["votes_in_all_scheduled_runs"] == blind["votes"] and report["versions_seen"] == blind["versions_seen"]
    for agent, count in (("claude", 2), ("nvidia", 3)):
        block = report["subjects"][agent]
        assert block["direction"]["60"]["votes"] == 3 == block["plan"]["plans"] and block["versions"]["count"] == count
        assert {v["version"] for v in block["versions"]["each"]} <= {v["version"] for v in blind["versions_seen"][agent]}
    assert report["subjects"]["claude"]["direction"]["60"]["gross_atr"] == pytest.approx(120 * 0.01 / 4)
    assert report["fusion_contribution"]["agents"]["gpt"]["counts"] == {"only_with": 3}


def test_runs_that_leave_the_measurement_are_named(db: Database, decided: None) -> None:
    at = live.START + timedelta(hours=2)
    with db.session() as s:
        add_run(s, 0, BEFORE - timedelta(hours=1))
        live.register(s, "op", BEFORE, KEEP, RULES)
        add_run(s, 1, at, failed=("gpt",))
        add_run(s, 2, at, timeframe="M5")
        add_run(s, 3, at, completed=False)
        shown = live.status(s, live.START + timedelta(days=1), KEEP, RULES)
        assert shown["decisions"] == 1 and shown["runs_left_out"] == {"timeframe M5": 1, "not finished": 1}
        assert shown["versions_seen"]["gpt"] == [] and shown["votes"]["gpt"] == {"invalid": 1}


def test_the_versions_name_what_changed_against_the_one_in_force(db: Database) -> None:
    at = live.START
    with db.session() as s:
        runs = [s.get(AnalysisRun, add_run(s, k, at + timedelta(hours=k), models={"gpt": m}, fields=f))
                for k, (m, f) in enumerate([("a", ()), ("b", ()), ("a", ()), ("a", ("events",))])]  # fmt: skip
        seen = live._versions_seen(runs, live._outputs(s, [r.id for r in runs]))["gpt"]
    assert [(v["changed"], v["answers"], v["came_back"]) for v in seen] == [
        ([], 2, 1), (["model"], 1, 0), (["snapshot_fields"], 1, 0)]  # fmt: skip


def test_a_fault_of_the_evaluation_shows_before_the_look_is_used(
    db: Database, decided: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sc, "pairs", lambda _: 1 / 0)
    monkeypatch.setattr(live, "_decision", lambda *a: pytest.fail("a quote was read"))
    with db.session() as s:
        prepared(s)
        with pytest.raises(ZeroDivisionError):
            live.look(s, "op", live.LOOK_FROM, RULES)
        assert live.status(s, live.LOOK_FROM, KEEP)["look_used"] is False


def test_the_look_judges_the_spread_over_the_registered_period(
    db: Database, decided: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[Any] = []
    real = sc.evaluate
    monkeypatch.setattr(sc, "evaluate", lambda d, **k: given.append(k["period"]) or real(d, **k))
    with db.session() as s:
        prepared(s)
        live.look(s, "op", live.LOOK_FROM, None)
    assert given == [(date(2027, 1, 4), date(2027, 4, 5))] * 2


def test_the_report_is_stored_before_it_is_shown_and_never_computed_twice(
    db: Database, decided: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.session() as s:
        prepared(s)
        first = live.look(s, "op", live.LOOK_FROM, None)
    monkeypatch.setattr(live, "_decision", lambda *a: pytest.fail("a quote was read again"))
    with db.session() as s:
        again = live.look(s, "op", live.LOOK_FROM + timedelta(days=9), None)
        assert again == json.loads(live.as_text(first))
        assert live.status(s, live.LOOK_FROM, KEEP)["result_stored"] is True


def test_the_claim_is_committed_before_the_first_quote_and_a_failed_look_is_used_up(
    db: Database, decided: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps: list[str] = []
    with db.session() as s:
        prepared(s)

    def broken(*_: Any) -> None:
        steps.append("quote")
        raise ZeroDivisionError

    monkeypatch.setattr(live, "_decision", broken)
    with pytest.raises(ZeroDivisionError), db.session() as s:
        event.listen(db.engine, "commit", lambda _: steps.append("commit"))  # a real one, not a savepoint
        live.look(s, "op", live.LOOK_FROM, None)
    assert steps[:2] == ["commit", "quote"]
    with db.session() as s:
        assert live.status(s, live.LOOK_FROM, KEEP)["look_used"] is True
        with pytest.raises(live.ScorecardClosed, match="used and failed"):
            live.look(s, "op", live.LOOK_FROM, None)


def test_a_protocol_changed_after_the_registration_does_not_use_the_look(
    db: Database, decided: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.session() as s:
        prepared(s)
        monkeypatch.setattr(sc, "PROTOCOL", {**sc.PROTOCOL, "subjects": ["x"]})
        assert live.status(s, live.LOOK_FROM, KEEP)["protocol_unchanged"] is False
        with pytest.raises(live.ScorecardClosed, match="changed after the registration"):
            live.look(s, "op", live.LOOK_FROM, None)
        assert live.status(s, live.LOOK_FROM, KEEP)["look_used"] is False


@pytest.mark.parametrize("part", ["SCOPE", "OD07_DECISION"])
def test_a_changed_scope_or_decision_does_not_use_the_look(
    db: Database, decided: None, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    with db.session() as s:
        prepared(s)
        monkeypatch.setattr(live, part, {**live.SCOPE, "looks": 2} if part == "SCOPE" else "another decision")
        with pytest.raises(live.ScorecardClosed, match="changed after the registration"):
            live.look(s, "op", live.LOOK_FROM, None)


def test_a_quote_history_that_was_pruned_is_seen_early_and_does_not_use_the_look(db: Database, decided: None) -> None:
    with db.session() as s:
        prepared(s, quotes_from=live.START + timedelta(hours=1))
        assert live.status(s, live.START + timedelta(days=10), 3_000_000)["history_reaches_the_start"] is False
        with pytest.raises(live.ScorecardClosed, match="no longer reaches the start"):
            live.look(s, "op", live.LOOK_FROM, None)
        assert live.status(s, live.LOOK_FROM, KEEP)["look_used"] is False


def test_every_recorded_field_makes_a_version_and_a_failure_does_not(db: Database) -> None:
    at = live.START + timedelta(hours=1)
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
        at = live.START + timedelta(hours=3)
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
    at = live.START + timedelta(hours=3)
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
        at = live.START + timedelta(hours=3)
        add_quotes(s, at - timedelta(minutes=5), 300, step=0.0)
        found = one_decision(s, 1, at)
        assert found is not None and found.t0 == at + timedelta(seconds=30) and found.trend == 1
        assert found.bars[0].time == at + timedelta(minutes=1) and found.bars[0].close == 100.0  # the bid
        down = one_decision(s, 2, at, closes=[100.0] * 10 + [104.0 - k for k in range(5)])
        assert down is not None and down.trend == -1
        late = live.START + timedelta(days=2)
        add_quotes(s, late + timedelta(minutes=2), 5)
        assert one_decision(s, 3, late) is None


def test_only_new_quotes_of_the_same_known_broker_are_read(db: Database, decided: None) -> None:
    with db.session() as s:
        at = live.START + timedelta(days=3)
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
        run = s.get(AnalysisRun, add_run(s, 1, live.START))
        vote = live._votes(run, live._outputs(s, [run.id])[run.id], None)["claude"]
        assert (vote.stop, vote.target, vote.ttl_minutes) == (3.0, 6.0, 60.0) and vote.payload is not None


def test_the_host_commands_are_blocked_while_od07_is_open(db: Database, monkeypatch: pytest.MonkeyPatch,
                                                          tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setenv("MAQ_HOME", str(tmp_path))
    monkeypatch.setenv("MAQ_API_DATABASE_URL", str(db.url))
    assert cli.main(["a7", "scorecard-register", "--operator", "op"]) == 3
    assert cli.main(["a7", "scorecard-look", "--operator", "op"]) == 3
    assert "Nothing was read" in capsys.readouterr().err
    assert cli.main(["a7", "scorecard-look"]) == 2
    assert cli.main(["a7", "scorecard-status"]) == 0
    assert json.loads(capsys.readouterr().out)["registered"] is False


def test_lost_fusion_files_are_refused_before_a_look_is_used(db: Database, decided: None, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setenv("MAQ_HOME", str(tmp_path))
    monkeypatch.setenv("MAQ_API_DATABASE_URL", str(db.url))
    monkeypatch.setattr(live, "look", lambda *a: pytest.fail("the look was reached"))
    assert cli.main(["a7", "scorecard-look", "--operator", "op"]) == 2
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
    assert users == {"cli.py", "intelligence/scorecard_live.py"}


def test_correlation_equals_the_standard_library() -> None:
    a, b = [1.0, 2.0, 4.0, 3.0], [2.0, 1.0, 5.0, 4.0]
    assert sc.correlation(a, b) == round(statistics.correlation(a, b), 4)
    assert sc.correlation([1.0, 1.0, 1.0], b[:3]) is None and math.isclose(sc._ranks([5, 1, 5])[0], 2.5)
