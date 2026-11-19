"""risk_guard.apply_basic_risk: the stop-loss check applies to trades only (2026-11-19)."""

from __future__ import annotations

from risk.risk_guard import apply_basic_risk

CONFIG = {"trade_level": {"require_stop_loss": True}}


def test_a_hold_without_a_stop_has_no_missing_stop_note() -> None:
    signal = {"action": "HOLD", "risk": {"stop_loss_pips": 0.0, "take_profit_pips": 0.0}}
    output, notes = apply_basic_risk(signal, CONFIG)
    assert output["action"] == "HOLD" and "missing_stop_loss" not in notes


def test_a_trade_without_a_stop_becomes_hold() -> None:
    for action in ("BUY", "SELL"):
        signal = {"action": action, "risk": {"stop_loss_pips": 0.0}}
        output, notes = apply_basic_risk(signal, CONFIG)
        assert output["action"] == "HOLD" and notes == ["missing_stop_loss"]
