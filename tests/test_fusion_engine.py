"""Tests for fusion engine."""

from __future__ import annotations

from fusion.fusion_engine import decision_signal, fuse_signals


def test_fusion_thresholds_buy() -> None:
    cfg = {"voting": {"thresholds": {"buy": 0.2, "sell": -0.2}, "default_weights": {}}}
    signals = [
        {"model": "gpt", "action": "BUY", "confidence": 0.6, "context": {"regime": "ranging"}},
        {"model": "claude", "action": "BUY", "confidence": 0.7, "context": {"regime": "ranging"}},
        {"model": "gemini", "action": "SELL", "confidence": 0.4, "context": {"regime": "ranging"}},
    ]
    result = fuse_signals(signals, cfg)
    assert result["action"] == "BUY"


def test_fusion_regime_required_fallback() -> None:
    cfg = {
        "regime_agreement": {
            "required": True,
            "min_agreement_ratio": 0.75,
            "fallback_action": "HOLD",
        },
        "voting": {"thresholds": {"buy": 0.2, "sell": -0.2}, "default_weights": {}},
    }
    signals = [
        {"model": "gpt", "action": "BUY", "confidence": 0.6, "context": {"regime": "ranging"}},
        {
            "model": "claude",
            "action": "BUY",
            "confidence": 0.7,
            "context": {"regime": "trending_up"},
        },
        {"model": "gemini", "action": "BUY", "confidence": 0.6, "context": {"regime": "volatile"}},
        {"model": "deepseek", "action": "BUY", "confidence": 0.6, "context": {"regime": "ranging"}},
    ]
    result = fuse_signals(signals, cfg)
    assert result["regime_ok"] is False
    assert result["action"] == "HOLD"


def _signal(model: str, action: str, confidence: float, regime: str = "ranging") -> dict:
    return {
        "model": model,
        "action": action,
        "confidence": confidence,
        "volume": 0.5,
        "context": {"regime": regime},
    }


def test_decision_signal_follows_regime_fallback() -> None:
    # All four vote BUY but disagree on regime: the gate says HOLD and no model
    # voted HOLD, so the representative is a BUY. Downstream must still see HOLD.
    cfg = {
        "regime_agreement": {
            "required": True,
            "min_agreement_ratio": 0.75,
            "fallback_action": "HOLD",
        },
        "voting": {"thresholds": {"buy": 0.2, "sell": -0.2}, "default_weights": {}},
    }
    signals = [
        _signal("gpt", "BUY", 0.9, "trending_up"),
        _signal("claude", "BUY", 0.8, "ranging"),
        _signal("gemini", "BUY", 0.7, "volatile"),
        _signal("deepseek", "BUY", 0.6, "trending_down"),
    ]
    fused = fuse_signals(signals, cfg)
    assert fused["representative_signal"]["action"] == "BUY"

    decision = decision_signal(fused)
    assert decision["action"] == "HOLD"
    assert decision["volume"] == 0.0
    assert decision["fusion_override"] == {"from": "BUY", "to": "HOLD"}


def test_decision_signal_follows_split_vote() -> None:
    cfg = {"voting": {"thresholds": {"buy": 0.35, "sell": -0.35}, "default_weights": {}}}
    signals = [
        _signal("gpt", "BUY", 0.9),
        _signal("claude", "BUY", 0.6),
        _signal("gemini", "SELL", 0.7),
        _signal("deepseek", "SELL", 0.6),
    ]
    fused = fuse_signals(signals, cfg)
    assert fused["action"] == "HOLD"
    assert decision_signal(fused)["action"] == "HOLD"


def test_decision_signal_keeps_agreeing_representative() -> None:
    cfg = {"voting": {"thresholds": {"buy": 0.2, "sell": -0.2}, "default_weights": {}}}
    signals = [_signal("gpt", "SELL", 0.8), _signal("claude", "SELL", 0.6)]
    fused = fuse_signals(signals, cfg)
    decision = decision_signal(fused)
    assert decision["action"] == "SELL"
    assert decision["volume"] == 0.5
    assert "fusion_override" not in decision
    # The fused result itself is not mutated.
    assert fused["representative_signal"] is not decision


def test_decision_signal_without_fusion_is_hold() -> None:
    assert decision_signal({})["action"] == "HOLD"


# --- quorum (operator decision 2026-11-18) -------------------------------------------------
def _production_like(**quorum: object) -> dict:
    return {
        "models": ["gpt", "claude", "gemini", "deepseek"],
        "voting": {"default_weights": dict.fromkeys(["gpt", "claude", "gemini", "deepseek"], 0.25),
                   "thresholds": {"strong_buy": 0.5, "buy": 0.35, "sell": -0.35, "strong_sell": -0.5}},
        "regime_agreement": {"required": True, "min_agreement_ratio": 0.75, "fallback_action": "HOLD"},
        **({"quorum": quorum} if quorum else {}),
    }  # fmt: skip


def test_one_vote_with_missing_agents_is_not_inflated() -> None:
    """The 2026-11-18 runs: DeepSeek SELL while Gemini and GPT failed -> HOLD, not SELL."""
    fused = fuse_signals([_signal("deepseek", "SELL", 0.62)], _production_like())
    assert fused["action"] == "HOLD"
    assert fused["directional_score"] == -0.25  # divided by all four configured weights
    assert fused["quorum"]["normalized_by"] == "configured_models"
    assert decision_signal(fused)["action"] == "HOLD"


def test_one_buy_and_one_hold_is_hold() -> None:
    """DeepSeek BUY + GPT HOLD used to become BUY (score +0.50 over the two that answered)."""
    fused = fuse_signals([_signal("deepseek", "BUY", 0.6), _signal("gpt", "HOLD", 0.5)],
                         _production_like())  # fmt: skip
    assert fused["action"] == "HOLD" and fused["directional_score"] == 0.25


def test_two_agreeing_agents_still_decide() -> None:
    fused = fuse_signals([_signal("deepseek", "SELL", 0.6), _signal("gpt", "SELL", 0.6)],
                         _production_like())  # fmt: skip
    assert fused["action"] == "SELL" and fused["quorum"]["ok"] is True
    assert fused["directional_score"] == -0.5 and fused["agreement_ratio"] == 0.5


def test_quorum_refuses_a_single_vote_even_with_a_strong_score() -> None:
    """With responding-only normalization one BUY scores +1.0; the quorum still says HOLD."""
    config = _production_like(normalize_by_configured_models=False, min_agreeing_agents=2)
    fused = fuse_signals([_signal("gpt", "BUY", 0.9)], config)
    assert fused["directional_score"] == 1.0 and fused["action"] == "HOLD"
    assert (
        fused["quorum"]["ok"] is False and fused["quorum"]["normalized_by"] == "responding_models"
    )


def test_the_old_behaviour_is_still_configurable() -> None:
    config = _production_like(normalize_by_configured_models=False, min_agreeing_agents=1)
    fused = fuse_signals([_signal("deepseek", "BUY", 0.6), _signal("gpt", "HOLD", 0.5)], config)
    assert fused["action"] == "BUY"


def test_the_schema_validates_the_quorum() -> None:
    import pytest

    from maq_core.config.models import FusionConfig

    assert (
        FusionConfig.model_validate(
            {"quorum": {"min_agreeing_agents": 3}}
        ).quorum.min_agreeing_agents
        == 3
    )
    assert FusionConfig.model_validate({}).quorum.min_agreeing_agents == 2  # safe default
    with pytest.raises(ValueError):
        FusionConfig.model_validate({"quorum": {"min_agreeing_agents": 0}})
    with pytest.raises(ValueError):
        FusionConfig.model_validate({"quorum": {"unknown": 1}})


def test_the_shipped_regime_threshold_passes_two_of_three_but_not_two_of_four() -> None:
    """Operator decision 2026-11-19: min_agreement_ratio 0.66 in config/fusion_config.yaml."""
    from pathlib import Path

    import yaml

    config = yaml.safe_load(
        (Path(__file__).parents[1] / "config" / "fusion_config.yaml").read_text()
    )
    ratio = config["regime_agreement"]["min_agreement_ratio"]
    assert 2 / 4 < ratio <= 2 / 3
