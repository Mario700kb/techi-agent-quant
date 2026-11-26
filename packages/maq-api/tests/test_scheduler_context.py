"""techi-ai-context/1 (v03.5.0; scheduling.context, scheduling.trading_modes)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.scheduling import context as ctx
from maq_api.scheduling.trading_modes import (
    TradingMode,
    counts_toward,
    hybrid_entry_check,
    qualification_split,
)

DONE = datetime(2026, 11, 26, 9, 1, 0, tzinfo=UTC)
# The spec's field list (TECHI_EA_PROTOCOL_V1.md section 8) without what the gateway adds.
SPEC_FIELDS = {"format", "context_id", "symbol", "analysis_id", "regime", "trend", "momentum",
               "volatility", "preferred_direction", "allowed_directions", "state", "confidence",
               "market_data_at", "analysed_at", "expires_at", "invalidation"}  # fmt: skip


def market(**changes: Any) -> dict[str, Any]:
    return {"kind": "live_demo", "account_kind": "demo", "freshness": "fresh", "bars_current": True,
            "broker_server": "ICMarketsSC-Demo", "quote_time": "2026-11-26T09:00:02.051000Z",
            "last_bar_time": "2026-11-26T08:45:00Z", "snapshot_taken_at": "2026-11-26T09:00:03Z",
            **changes}  # fmt: skip


def fusion(action: str, b: int, s: int, h: int, *, regime_ok: bool = True, score: float | None = None,
           quorum_ok: bool = True) -> dict[str, Any]:  # fmt: skip
    return {"action": action, "directional_score": (b - s) * 0.25 if score is None else score,
            "regime": "trending_down", "regime_ok": regime_ok, "average_confidence": 0.5525,
            "details": {"counts": {"BUY": b, "SELL": s, "HOLD": h},
                        "quorum": {"ok": quorum_ok, "min_agreeing_agents": 2},
                        "thresholds": {"buy": 0.35, "sell": -0.35}}}  # fmt: skip


def facts(
    f: dict[str, Any] | None, signal: dict[str, Any] | None = None, **changes: Any
) -> dict[str, Any]:
    outputs = [
        {"agent": "deepseek", "status": "ok", "action": "SELL", "confidence": 0.62,
         "stop_loss_pips": 600, "ttl_minutes": 45, "reason_codes": ["downtrend_intact"],
         "invalidation": ["M15 close above 3590"]},
        {"agent": "gemini", "status": "ok", "action": "SELL", "confidence": 0.58, "stop_loss_pips": 700},
        {"agent": "gpt", "status": "ok", "action": "HOLD", "confidence": 0.4,
         "reason_codes": ["poor_risk_reward", "FORMING_BAR_UNCONFIRMED", "mid_range_no_edge"]},
        {"agent": "claude", "status": "error", "action": None},
    ]  # fmt: skip
    base = {"symbol": "XAUUSD", "analysis_id": "req1", "run_id": "run1", "timeframe": "M15",
            "fusion": f, "signal": signal, "outputs": outputs, "market_data": market(),
            "features": {"trend": "down", "momentum": "down", "volatility": "normal", "digits": 2,
                         "point": 0.01, "reference_price": 3571.68, "atr14_price": 4.0,
                         "basis": "analysis_snapshot_50_bars"},
            "analysed_at": DONE.isoformat()}  # fmt: skip
    return {**base, **changes}


APPROVED = {"research_action": "SELL", "final_action": "SELL", "risk_outcome": "approved"}
REJECTED = {"research_action": "SELL", "final_action": "HOLD", "risk_outcome": "rejected"}
NOT_APPLICABLE = {
    "research_action": "HOLD",
    "final_action": "HOLD",
    "risk_outcome": "not_applicable",
}


def test_an_approved_sell_on_verified_closed_candle_data_is_actionable() -> None:
    built = ctx.build(facts(fusion("SELL", 0, 3, 1), APPROVED), ttl_minutes=60, context_id="c" * 32)
    body = built.body
    assert set(body) == SPEC_FIELDS and ctx.validate(body) == []
    assert body["format"] == "techi-ai-context/1" and body["state"] == "ACTIONABLE"
    assert body["preferred_direction"] == "sell" and body["allowed_directions"] == ["sell"]
    assert (
        body["regime"] == "trending_down" and body["trend"] == "down" and body["momentum"] == "down"
    )
    assert body["confidence"] == 0.5525
    assert (
        body["market_data_at"] == "2026-11-26T09:00:02Z"
        and body["analysed_at"] == "2026-11-26T09:01:00Z"
    )
    assert body["expires_at"] == "2026-11-26T09:46:00Z"  # min(60 operator, 45 agent ttl)
    # the stop of the representative (most confident SELL: 600 pips = 6.00) above the reference
    assert body["invalidation"] == {"price_above": 3577.68, "price_below": None}
    assert built.details["risk_status"] == "risk_passed" and built.details["hold_reasons"] == []
    assert built.details["provenance"]["verified"] is True
    assert built.details["conditional_setup"] == ["M15 close above 3590"]


@pytest.mark.parametrize(
    ("f", "signal", "state", "reason", "preferred"),
    [
        (
            fusion("HOLD", 0, 2, 2, regime_ok=False, score=-0.5),
            NOT_APPLICABLE,
            "WATCH",
            "fusion_regime_disagreement",
            "sell",
        ),
        (fusion("HOLD", 0, 1, 3), NOT_APPLICABLE, "WATCH", "fusion_single_vote", "sell"),
        (
            fusion("HOLD", 1, 2, 1, score=-0.25),
            NOT_APPLICABLE,
            "WATCH",
            "fusion_conflicting_votes",
            "sell",
        ),
        (
            fusion("HOLD", 1, 1, 2, score=0.0),
            NOT_APPLICABLE,
            "HOLD",
            "fusion_conflicting_votes",
            "none",
        ),
        (
            fusion("HOLD", 0, 2, 2, quorum_ok=False, score=-0.5),
            NOT_APPLICABLE,
            "WATCH",
            "fusion_quorum_not_met",
            "sell",
        ),
        (fusion("HOLD", 0, 0, 4), NOT_APPLICABLE, "HOLD", "fusion_unanimous_hold", "none"),
        (fusion("SELL", 0, 3, 1), REJECTED, "WATCH", "risk_rejected", "sell"),
        (None, None, "HOLD", "analysis_failed", "none"),
    ],
)
def test_watch_and_hold_never_authorize_a_trade(f: dict[str, Any] | None, signal: dict[str, Any] | None,
                                                 state: str, reason: str, preferred: str) -> None:  # fmt: skip
    built = ctx.build(facts(f, signal), ttl_minutes=60)
    body = built.body
    assert body["state"] == state and reason in built.details["hold_reasons"]
    assert body["preferred_direction"] == preferred
    assert body["allowed_directions"] == [] and body["invalidation"] == {
        "price_above": None,
        "price_below": None,
    }
    assert built.details["executable"] is False
    for side in ("buy", "sell"):  # the backend's HYBRID rule refuses every entry
        assert hybrid_entry_check(body, symbol="XAUUSD", side=side, now=DONE) in (
            "ai_context_state",
            "ai_context_direction",
        )


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"freshness": "stale"}, "data_not_fresh"),
        ({"bars_current": False}, "bars_not_current"),
        ({"kind": "historical_demo"}, "data_not_live"),
        ({"broker_server": None}, "provenance_unverified"),
        (
            {"last_bar_time": "2026-11-26T09:00:00Z"},
            "candle_incomplete",
        ),  # still forming at 09:00:03
        (
            {"last_bar_time": "2026-11-26T08:30:00Z"},
            "candle_incomplete",
        ),  # not the latest closed bar
    ],
)
def test_unverified_or_incomplete_data_make_it_hold(changes: dict[str, Any], reason: str) -> None:
    built = ctx.build(
        facts(fusion("SELL", 0, 3, 1), APPROVED, market_data=market(**changes)), ttl_minutes=60
    )
    assert built.body["state"] == "HOLD" and built.body["preferred_direction"] == "none"
    assert reason in built.details["hold_reasons"]
    assert built.details["provenance"]["verified"] is False


def test_risk_status_distinguishes_not_evaluated_passed_and_rejected() -> None:
    assert ctx.risk_status(None) == "risk_not_evaluated"
    assert ctx.risk_status(NOT_APPLICABLE) == "risk_not_evaluated"
    assert ctx.risk_status(APPROVED) == "risk_passed"
    assert ctx.risk_status(REJECTED) == "risk_rejected"
    built = ctx.build(facts(fusion("HOLD", 0, 0, 4), NOT_APPLICABLE), ttl_minutes=60)
    assert built.details["risk_status"] == "risk_not_evaluated"


def test_the_agent_hold_reasons_are_grouped_into_standard_themes() -> None:
    built = ctx.build(facts(fusion("HOLD", 0, 0, 4), NOT_APPLICABLE), ttl_minutes=60)
    assert built.details["agent_hold_themes"] == {
        "forming_candle": 1,
        "no_edge": 1,
        "poor_risk_reward": 1,
    }
    assert ctx.reason_theme("SWING_STOP_TOO_FAR") == "poor_risk_reward"
    assert ctx.reason_theme("low_asian_liquidity") == "session_liquidity"
    assert ctx.reason_theme("existing_short_open") == "existing_position"
    assert ctx.reason_theme("wide_spread") == "spread"
    assert ctx.reason_theme("xyz") == "other"


def test_a_stop_in_an_implausible_unit_gives_no_invalidation_level() -> None:
    f = facts(fusion("SELL", 0, 3, 1), APPROVED)
    f["outputs"][0]["stop_loss_pips"] = 6  # 0.06 in price: 0.015 ATR, likely a 1.00-pip reading
    built = ctx.build(f, ttl_minutes=60)
    assert built.body["state"] == "ACTIONABLE"
    assert built.body["invalidation"] == {"price_above": None, "price_below": None}
    assert "below" in str(built.details["units_check"])


def test_expiry_and_the_hybrid_entry_rule() -> None:
    body = ctx.build(facts(fusion("SELL", 0, 3, 1), APPROVED), ttl_minutes=30).body
    expires = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
    assert expires == DONE + timedelta(minutes=30)
    assert ctx.is_live(body, expires - timedelta(seconds=1)) and not ctx.is_live(body, expires)
    check = hybrid_entry_check
    assert check(body, symbol="XAUUSD", side="sell", now=DONE) is None
    assert check(body, symbol="XAUUSD", side="sell", now=expires) == "ai_context_expired"
    assert check(body, symbol="XAUUSD", side="buy", now=DONE) == "ai_context_direction"
    assert check(body, symbol="EURUSD", side="sell", now=DONE) == "ai_context_symbol"
    assert check(None, symbol="XAUUSD", side="sell", now=DONE) == "ai_context_missing"
    assert (
        check(body, symbol="XAUUSD", side="sell", now=DONE, price=3577.68)
        == "ai_context_invalidated"
    )
    assert check(body, symbol="XAUUSD", side="sell", now=DONE, price=3577.67) is None
    signed = {
        **body,
        "issued_at": "2026-11-26T09:01:01Z",
        "seq": 5,
        "digest": "d" * 64,
        "hmac": "h" * 64,
    }
    assert check(signed, symbol="XAUUSD", side="sell", now=DONE) is None
    assert (
        check({**body, "extra": 1}, symbol="XAUUSD", side="sell", now=DONE) == "ai_context_invalid"
    )


def test_validation_refuses_a_silent_format_change() -> None:
    body = ctx.build(facts(fusion("SELL", 0, 3, 1), APPROVED), ttl_minutes=60).body
    assert ctx.validate({**body, "setup": "x"}) == ["unknown keys: setup"]
    assert ctx.validate({**body, "seq": 1}) and ctx.validate({**body, "seq": 1}, signed=True) == []
    watch = {**body, "state": "WATCH"}
    assert any("never authorizes" in p for p in ctx.validate(watch))
    assert ctx.validate({**body, "expires_at": body["analysed_at"]}) == [
        "expires_at must be after analysed_at"
    ]
    assert "confidence" in ctx.validate({**body, "confidence": 1.5})
    assert ctx.validate({**body, "regime": "bullish"}) == ["regime: 'bullish'"]


def test_hybrid_results_never_count_as_strategy_only_qualification() -> None:
    rows = [
        {"version_id": "v1", "trading_mode": "STRATEGY_ONLY", "net": 10.0},
        {"version_id": "v1", "trading_mode": "HYBRID", "net": 25.0},
        {"version_id": "v1", "trading_mode": "AI_FUSION", "net": 5.0},
        {"version_id": "v1", "net": 1.0},
        {"version_id": "v2", "trading_mode": "STRATEGY_ONLY", "net": 3.0},
    ]
    split = qualification_split(rows, version_id="v1")
    assert [r["net"] for r in split.for_mode(TradingMode.STRATEGY_ONLY)] == [10.0]
    assert [r["net"] for r in split.for_mode(TradingMode.HYBRID)] == [25.0]
    assert sorted(reason for _, reason in split.excluded) == [
        "ai_fusion_never_qualifies_a_strategy",
        "other_version",
        "trading_mode_unknown",
    ]
    assert not counts_toward(rows[1], TradingMode.STRATEGY_ONLY)
    assert not counts_toward(rows[0], TradingMode.HYBRID)
    assert counts_toward(rows[0], TradingMode.STRATEGY_ONLY)
    assert not counts_toward(rows[2], TradingMode.AI_FUSION)


def test_the_default_sender_sends_nothing() -> None:
    import asyncio

    sender = ctx.NoopContextSender()
    assert sender.configured is False
    result = asyncio.run(sender.send_context({"format": ctx.FORMAT}))
    assert result.sent is False and result.seq is None
