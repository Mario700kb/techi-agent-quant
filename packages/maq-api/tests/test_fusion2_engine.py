"""AI Fusion 2.0 deterministic rules: contracts, position manager, aggregation, entry semantics, costs, flags,
state-aware scheduler, S0. Synthetic numbers only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from maq_api.fusion2 import costs, entry, flags, management, profiles
from maq_api.fusion2 import position_manager as pm
from maq_api.fusion2.contracts import EntryPlan, ManagementRecommendation
from maq_api.fusion2.s0 import Collector
from maq_api.scheduling import state_aware
from maq_api.scheduling.gate import Decision
from maq_api.settings import ApiSettings, SettingsError

T0 = datetime(2026, 1, 5, 12, tzinfo=UTC)
AGENTS = ["claude", "deepseek", "gemini", "gpt"]


def position(side: str = "BUY", **extra: Any) -> pm.Position:
    sign = 1 if side == "BUY" else -1
    base: dict[str, Any] = {
        "position_id": "p1", "side": side, "volume": 0.1, "entry_price": 1000.0, "initial_stop": 1000.0 - sign * 10,
        "stop": 1000.0 - sign * 10, "take_profit": 1000.0 + sign * 30, "opened_at": T0,
        "expires_at": T0 + timedelta(hours=2), "initial_risk": 100.0, "money_per_price": 10.0}  # fmt: skip
    return pm.Position(**{**base, **extra})


def quote(price: float, side: str = "BUY", minutes: float = 1, spread: float = 0.2) -> pm.Quote:
    """A quote whose EXIT price for ``side`` is ``price``."""
    at = T0 + timedelta(minutes=minutes)
    return (
        pm.Quote(price, price + spread, at, at)
        if side == "BUY"
        else pm.Quote(price - spread, price, at, at)
    )


def rec(action: str = "CLOSE", agent: str = "gpt", **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "contract": "techi-position-intelligence/1", "agent": agent, "position_id": "p1", "expected_state_version": 1,
        "action": action, "decided_at": T0 + timedelta(seconds=30), "valid_until": T0 + timedelta(minutes=10),
        "reason": "test", "model_score": 0.6}  # fmt: skip
    if action == "PROTECT":
        body["protection"] = {"kind": "breakeven"}
    return {**body, **extra}


def parsed(**kw: Any) -> ManagementRecommendation:
    return ManagementRecommendation.model_validate(rec(**kw))


# ---------------------------------------------------------------- position manager
@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_the_baseline_exits_use_the_closing_side_and_the_baseline_order(side: str) -> None:
    sign = 1 if side == "BUY" else -1
    late = 121  # after the time limit
    cases = [(1000 - sign * 10, 1, "stop_loss"), (1000 + sign * 30, 1, "take_profit"), (1000.0, late, "expired"),
             (1000 - sign * 12, late, "stop_loss"), (1000.0, 1, None)]  # fmt: skip
    for price, minutes, reason in cases:
        result = pm.step(position(side), quote(price, side, minutes))
        assert result.close_reason == reason
        assert result.exit_price == (price if reason else None)
    halted = pm.step(position(side), quote(1000.0, side), flatten=True)
    assert halted.close_reason == "kill_switch"
    # a stop and a flatten at the same quote: one close at the same price, whatever the label
    both = pm.step(position(side), quote(1000 - sign * 11, side), flatten=True)
    assert both.close_reason == "stop_loss" and both.exit_price == 1000 - sign * 11


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_breakeven_covers_the_costs_once_and_protects_only_from_the_next_quote(side: str) -> None:
    sign = 1 if side == "BUY" else -1
    fees = pm.Costs(commission_per_lot=20.0)  # 2 money for 0.1 lot = 0.2 price
    below = pm.step(position(side), quote(1000 + sign * 10.1, side), policy="P4", costs=fees)
    assert below.stop_moved is None  # +1 R gross is not +1 R net
    moved = pm.step(position(side), quote(1000 + sign * 10.3, side), policy="P4", costs=fees)
    assert moved.close_reason is None
    assert moved.position.stop == pytest.approx(1000 + sign * 0.2)
    assert moved.position.state_version == 2 and moved.position.breakeven_done
    assert pm.net(position(side), moved.position.stop, fees) == pytest.approx(0)
    again = pm.step(moved.position, quote(1000 + sign * 20, side, 2), policy="P4", costs=fees)
    assert again.stop_moved is None  # once
    out = pm.step(again.position, quote(1000 + sign * 0.1, side, 3), policy="P4", costs=fees)
    assert out.close_reason == "stop_loss" and out.exit_price == 1000 + sign * 0.1
    assert pm.step(position(side), quote(1000 + sign * 25, side), policy="A0").stop_moved is None


def test_the_stop_can_never_be_widened_removed_or_moved_onto_the_price() -> None:
    held = position()
    for wanted in (985.0, 990.0, float("nan"), 0.0, -5.0):
        assert pm.tighten(held, wanted, quote(1005.0), 0.0)[0] is None
    assert pm.tighten(held, 1005.0, quote(1005.0), 0.0) == (None, "stop_too_close_to_the_price")
    assert pm.tighten(held, 1004.5, quote(1005.0), 1.0) == (None, "stop_too_close_to_the_price")
    assert pm.tighten(held, 1003.0, quote(1005.0), 1.0) == (1003.0, "ok")
    wide = parsed(action="PROTECT", protection={"kind": "trail", "distance": 50.0})
    refused = pm.step(held, quote(1005.0), recommendation=wide)
    assert (
        refused.position.stop == 990.0
        and "protection_refused:stop_would_not_tighten" in refused.notes
    )
    for bad in ({"stop": 989.0}, {"stop": float("nan")}, {"volume": 0.0}, {"initial_stop": 1001.0},
                {"expires_at": T0}):  # fmt: skip
        with pytest.raises(ValueError):
            position(**bad)


@given(st.lists(st.tuples(st.floats(900, 1100), st.floats(0.01, 5)), min_size=1, max_size=40),
       st.sampled_from(["BUY", "SELL"]), st.sampled_from(["A0", "P4"]), st.floats(0.5, 80))  # fmt: skip
def test_property_risk_never_grows(
    path: list[tuple[float, float]], side: Any, policy: Any, trail: float
) -> None:
    held = position(side)
    start = held
    for i, (price, spread) in enumerate(path):
        now = quote(price, side, 1 + i * 0.1, spread)
        advice = parsed(action="PROTECT", expected_state_version=held.state_version,
                        protection={"kind": "trail", "distance": trail})  # fmt: skip
        result = pm.step(held, now, policy=policy, recommendation=advice)
        after = result.position
        assert after.sign * (after.stop - held.stop) >= 0  # only ever tighter
        assert (after.volume, after.expires_at, after.initial_risk, after.entry_price, after.take_profit) == (
            start.volume, start.expires_at, start.initial_risk, start.entry_price, start.take_profit)  # fmt: skip
        if result.close_reason:
            assert result.stop_moved is None
            break
        held = after


@pytest.mark.parametrize(("extra", "why"), [
    ({"position_id": "other"}, "wrong_position"),
    ({"expected_state_version": 2}, "stale_state_version"),
    ({"decided_at": T0 - timedelta(minutes=5), "valid_until": T0 + timedelta(minutes=5)}, "decided_before_the_position"),
    ({"valid_until": T0 + timedelta(seconds=45)}, "recommendation_expired"),
    ({"decided_at": T0 + timedelta(minutes=5)}, "decided_in_the_future"),
])  # fmt: skip
def test_an_unusable_close_changes_nothing(extra: dict[str, Any], why: str) -> None:
    result = pm.step(position(), quote(1001.0), recommendation=parsed(**extra))
    assert result.close_reason is None and result.notes == (f"recommendation_refused:{why}",)


def test_keep_close_invalidate_and_protection_without_ai() -> None:
    assert (
        pm.step(position(), quote(1001.0), recommendation=parsed(action="KEEP")).close_reason
        is None
    )
    assert pm.step(position(), quote(1001.0), recommendation=parsed()).close_reason == "ai_close"
    gone = pm.step(position(), quote(1001.0), recommendation=parsed(action="INVALIDATE"))
    assert gone.close_reason == "thesis_invalidated"
    # a stop and an AI close at the same quote: the deterministic stop is the reason
    assert pm.step(position(), quote(989.0), recommendation=parsed()).close_reason == "stop_loss"
    # the AI is unavailable: every deterministic exit still works
    assert pm.step(position(), quote(989.0), recommendation=None).close_reason == "stop_loss"
    moved = pm.step(position(), quote(1005.0), recommendation=parsed(action="PROTECT"))
    assert moved.position.stop == 1000.0


# ---------------------------------------------------------------- contracts and aggregation
def test_the_contracts_are_closed_and_legacy_answers_are_never_translated() -> None:
    for bad in ({"action": "REVERSE"}, {"model_score": 1.5}, {"volume": 1.0}, {"protection": {"kind": "breakeven"}},
                {"valid_until": T0 + timedelta(hours=3)}, {"decided_at": T0.replace(tzinfo=None)}):  # fmt: skip
        with pytest.raises(ValidationError):
            ManagementRecommendation.model_validate({**rec(), **bad})
    for legacy in ({"action": "HOLD", "confidence": 0.9}, {"action": "SELL", "confidence": 0.9}):
        assert management.parse("gpt", legacy) == "not_a_management_answer"
    assert management.parse("gpt", None) == "missing_response"
    assert management.parse("gpt", {**rec(), "action": "HOLD"}) == "invalid_response"
    assert management.parse("claude", rec()) == "agent_mismatch"


def answers(*actions: str | None, **extra: Any) -> dict[str, Any]:
    return {a: rec(x, a, **extra) for a, x in zip(AGENTS, actions, strict=True) if x is not None}


@pytest.mark.parametrize(("actions", "action", "code"), [
    (("CLOSE", "CLOSE", "CLOSE", "KEEP"), "CLOSE", "consensus"),
    (("CLOSE", "CLOSE", "INVALIDATE", None), "CLOSE", "consensus"),
    (("INVALIDATE", "INVALIDATE", "CLOSE", None), "INVALIDATE", "consensus"),
    (("CLOSE", "CLOSE", "KEEP", "KEEP"), None, "exit_without_consensus"),
    (("CLOSE", "CLOSE", None, None), None, "exit_without_consensus"),
    (("PROTECT", "PROTECT", "KEEP", None), "PROTECT", "consensus"),
    (("PROTECT", "KEEP", "KEEP", None), None, "protect_without_consensus"),
    (("KEEP", "KEEP", None, None), "KEEP", "consensus"),
    (("KEEP", None, None, None), None, "too_few_responses"),
    ((None, None, None, None), None, "no_usable_response"),
])  # fmt: skip
def test_management_aggregation(
    actions: tuple[str | None, ...], action: str | None, code: str
) -> None:
    out = management.aggregate(answers(*actions), AGENTS, position(), T0 + timedelta(minutes=1))
    assert (out.action, out.code) == (action, code)
    assert (out.recommendation is None) == (action in (None, "KEEP"))


def test_aggregation_refuses_stale_conflicting_and_misaddressed_answers() -> None:
    closed = management.aggregate(
        answers("CLOSE", "CLOSE", "CLOSE", "CLOSE"), AGENTS, None, T0 + timedelta(minutes=1)
    )
    assert closed.action is None and closed.code == "position_not_open"
    stale = management.aggregate(answers("CLOSE", "CLOSE", "CLOSE", "CLOSE"), AGENTS, position(state_version=2),
                                 T0 + timedelta(minutes=1))  # fmt: skip
    assert stale.code == "no_usable_response" and set(stale.refused.values()) == {
        "stale_state_version"
    }
    mixed = answers("PROTECT", "PROTECT", None, None)
    mixed["deepseek"]["protection"] = {"kind": "trail", "distance": 3.0}
    assert (
        management.aggregate(mixed, AGENTS, position(), T0 + timedelta(minutes=1)).code
        == "conflicting_protection"
    )
    trails = answers("PROTECT", "PROTECT", None, None)
    for agent, distance in (("claude", 2.0), ("deepseek", 5.0)):
        trails[agent]["protection"] = {"kind": "trail", "distance": distance}
    out = management.aggregate(trails, AGENTS, position(), T0 + timedelta(minutes=1))
    assert (
        out.recommendation
        and out.recommendation.protection
        and out.recommendation.protection.distance == 5.0
    )
    extra = management.aggregate(
        {"intruder": rec("CLOSE", "intruder")}, AGENTS, position(), T0 + timedelta(minutes=1)
    )
    assert extra.refused["intruder"] == "unexpected_agent" and extra.action is None


# ---------------------------------------------------------------- entry semantics
def plan(side: str = "BUY", kind: str = "LIMIT", **extra: Any) -> EntryPlan:
    price = {"entry_price": 1000.0} if kind == "LIMIT" else {}
    return EntryPlan(**{  # type: ignore[arg-type]
        "analysis_id": "a", "run_id": "r", "instrument": "XAUUSD", "profile": "INTRADAY", "side": side,
        "entry_type": kind, **price, "valid_from": T0, "valid_until": T0 + timedelta(hours=1), "stop_loss_pips": 100,
        "take_profit_pips": 200, "position_ttl_minutes": 60, "max_risk_fraction": 0.01, "atr_at_decision": 5.0,
        **extra})  # fmt: skip


def seen(bid: float, ask: float, minutes: float = 5) -> pm.Quote:
    at = T0 + timedelta(minutes=minutes)
    return pm.Quote(bid, ask, at, at)


def test_limit_orders_trigger_on_the_executable_side_and_never_become_market() -> None:
    buy, sell, market = plan(), plan("SELL"), plan(kind="MARKET")
    assert (
        entry.observe(buy, T0, seen(999.9, 1000.1)).state == "wait"
    )  # the bid touched, the ask did not
    hit = entry.observe(buy, T0, seen(998.0, 998.2))
    assert hit.state == "trigger" and hit.fill_price == 1000.0  # no price improvement is credited
    assert entry.observe(sell, T0, seen(999.9, 1000.1)).state == "wait"
    assert entry.observe(sell, T0, seen(1001.0, 1001.2)).fill_price == 1000.0
    assert entry.observe(market, T0, seen(999.0, 999.2)).fill_price == 999.2
    assert entry.check_arm(buy, seen(998.0, 998.2)).reason == "limit_already_marketable"
    assert entry.check_arm(sell, seen(1001.0, 1001.2)).reason == "limit_already_marketable"
    assert entry.check_arm(buy, seen(1001.0, 1001.2)).state == "wait"


def test_expiry_invalidation_old_quotes_and_the_spread_limit() -> None:
    assert entry.observe(plan(), T0, seen(998, 998.2, 60)).reason == "plan_expired"
    broken = plan(invalidation_price=995.0)
    assert entry.observe(broken, T0, seen(994.0, 994.2)).state == "invalidate"
    old = pm.Quote(998.0, 998.2, T0 + timedelta(minutes=5), T0 - timedelta(seconds=1))
    assert entry.observe(plan(), T0, old).state == "wait"  # a quote from before the plan was armed
    assert (
        entry.observe(plan(max_spread=0.1), T0, seen(998, 998.2)).reason
        == "spread_above_plan_limit"
    )
    for bad in ({"entry_price": None}, {"stop_loss_pips": 0}, {"max_risk_fraction": 0.02}, {"instrument": "EURUSD"},
                {"valid_until": T0}, {"invalidation_price": 1001.0}, {"min_reward_risk": 0.5}):  # fmt: skip
        with pytest.raises(ValidationError):
            plan(**bad)


@pytest.mark.parametrize(("raw", "expected"), [
    ({"type": "market", "price": None}, ("MARKET", None)), ({"type": "limit", "price": 12.5}, ("LIMIT", 12.5)),
    ({"type": "limit", "price": None}, "limit_without_price"), ({"type": "stop", "price": 1}, "entry_type_unknown"),
    (None, "entry_missing"),
])  # fmt: skip
def test_the_proposed_entry_is_read_strictly(raw: Any, expected: Any) -> None:
    assert entry.proposed_entry({"entry": raw}) == expected
    record = entry.baseline_semantics({"entry": raw})
    assert record["executed_as"] == "market" and record["matches_proposal"] is (
        expected == ("MARKET", None)
    )


# ---------------------------------------------------------------- costs
def trade_facts(**extra: Any) -> dict[str, Any]:
    return {
        "tick_size": 0.01,
        "tick_value_used": 1.0,
        "spread_at_entry": 0.2,
        "commission_per_lot": 0.0,
        **extra,
    }


def test_costs_charge_the_spread_once_and_name_what_is_missing() -> None:
    row = costs.breakdown(side="BUY", volume=0.1, profit=-103.0, risk_money=100.0, close_reason="stop_loss",
                          details=trade_facts(exit_slippage=0.3))  # fmt: skip
    assert row["net_recorded"] == row["gross"] == -103.0  # the spread is inside the prices
    assert row["spread_cost_included"] == 2.0 and row["stop_overrun_money"] == 3.0
    assert row["realized_r"] == -1.03 and not row["complete"]
    assert {"commission", "swap", "entry_slippage"} <= set(row["missing"])
    charged = costs.breakdown(side="BUY", volume=0.1, profit=50.0, risk_money=100.0, close_reason="expired",
                              details=trade_facts(commission_per_lot=7.0))  # fmt: skip
    assert (
        charged["commission_not_deducted"] == 0.7 and charged["net_recorded"] == 50.0
    )  # shown, never rewritten
    empty = costs.breakdown(
        side="SELL", volume=0.1, profit=5.0, risk_money=None, close_reason="expired", details=None
    )
    assert empty["realized_r"] is None and "tick_value" in empty["missing"]


@pytest.mark.parametrize(("details", "cause"), [
    ({"exit_slippage": 0.0}, "none"), ({"exit_slippage": 0.3}, "unknown_no_exit_evidence"),
    ({"exit_slippage": 0.3, "exit_evidence": {}}, "unknown_no_quote_time"),
    ({"exit_slippage": 0.3, "exit_evidence": {"read_at": "2026-01-05T12:00:30Z", "quote_time": "2026-01-05T12:00:00Z"}},
     "old_quote"),
    ({"exit_slippage": 0.3, "exit_evidence": {"read_at": "2026-01-05T12:00:02Z", "quote_time": "2026-01-05T12:00:00Z"}},
     "gap_or_move_between_polls"),
    ({"exit_slippage": 0.3, "exit_evidence": {"server_changed": True}}, "quote_source_changed"),
])  # fmt: skip
def test_stop_overruns_are_attributed_only_as_far_as_the_record_proves(
    details: dict[str, Any], cause: str
) -> None:
    assert costs.overrun_cause(details, "stop_loss") == cause
    assert costs.overrun_cause(details, "expired") is None


# ---------------------------------------------------------------- flags and profiles
def test_every_capability_is_off_by_default_and_needs_both_levels() -> None:
    assert ApiSettings.from_env({}).fusion2_capabilities == frozenset()
    every = frozenset(flags.BY_NAME)
    assert flags.effective(frozenset(), every) == flags.effective(every, frozenset()) == frozenset()
    assert flags.effective(every, {flags.LOCAL_PLANS}) == frozenset()  # prerequisites
    on = flags.effective(every, every)
    assert on == every
    assert flags.POSITION_INTELLIGENCE not in flags.effective(every, every - {flags.SHADOW_PAPER})
    with pytest.raises(SettingsError):
        ApiSettings.from_env({"MAQ_API_FUSION2_CAPABILITIES": "shadow_paper,scalping_s1"})
    assert flags.SCALPING_S1_RELEASED is False
    assert [p.name for p in profiles.PROFILES if p.status == "baseline"] == ["INTRADAY"]
    assert {p.instrument for p in profiles.PROFILES} == {"XAUUSD"}


# ---------------------------------------------------------------- scheduler
CFG = {"periodic_context_minutes": 60}


def refine(
    kind: str, state: state_aware.TradingState, last: float = 20, key: str | None = None
) -> str:
    start = Decision("start", "start", {"kind": kind, "key": f"{kind}|M15"})
    return state_aware.refine(start, state, now=T0, last_start=T0 - timedelta(minutes=last), last_state_key=key,
                              settings=CFG).code  # fmt: skip


def test_the_state_aware_gate_only_removes_analyses() -> None:
    free = state_aware.TradingState()
    new = state_aware.TradingState("p", T0 - timedelta(minutes=5))
    stable = state_aware.TradingState("p", T0 - timedelta(minutes=50))
    waiting = state_aware.TradingState(plan_id="x")
    assert (
        refine("periodic", free) == refine("breakout", stable) == refine("breakout", new) == "start"
    )
    assert refine("context_expired", new) == "state_position_new"
    assert refine("context_expired", stable) == "state_position_stable"
    assert refine("periodic", waiting) == "state_plan_active"
    assert refine("periodic", stable, last=61) == "start"
    assert refine("context_expired", new, last=120) == "start"  # starvation protection
    assert refine("breakout", stable, key=stable.key({"key": "breakout|M15"})) == "state_unchanged"
    for code in (
        "busy",
        "cooldown",
        "max_runs_per_day",
        "max_cycles_per_hour",
        "account_limit",
        "dry_run",
    ):
        skip = Decision("skip", code, {"kind": "breakout", "key": "k"})
        assert (
            state_aware.refine(
                skip, free, now=T0, last_start=None, last_state_key=None, settings=CFG
            )
            is skip
        )


# ---------------------------------------------------------------- S0
def test_s0_keeps_aggregates_only_and_never_claims_tick_coverage() -> None:
    collector = Collector()
    start = datetime(2026, 1, 5, 12, 59, 0, tzinfo=UTC)
    for i in range(20):  # every 2 s; the quote changes every second poll, then a 14 s gap
        at = start + timedelta(seconds=2 * i)
        stamp = start + timedelta(seconds=4 * (i // 2)) if i < 18 else start + timedelta(seconds=50)
        assert collector.sample(at, 1000.0, 1000.2, stamp) is None
    collector.sample(start + timedelta(seconds=42), None, None, None)
    finished = collector.sample(
        start + timedelta(seconds=62), 1000.0, 1000.2, start + timedelta(seconds=61)
    )
    assert finished is not None
    hour, record = finished
    assert hour.hour == 12 and record["polls"] == 21 and record["unavailable"] == 1
    assert record["gaps_over_10s"] == 1 and record["poll_interval_s"]["p50"] == 2.0
    assert "not a tick stream" in record["coverage"] and "1000" not in str(record)
